#!/usr/bin/env python3
"""shopify-oversell-check: find products your Shopify store still sells that your supplier has sold out.

    python3 oversell_check.py YOUR-STORE.com SUPPLIER-STORE.com [--vendor "Brand"] [--json | --csv] [--quiet]

Both stores must run on Shopify. The script reads the public catalogue that every Shopify
storefront publishes at /products.json, matches variants by SKU, and lists:

  oversell  in stock in your store, sold out at the supplier
            (you can take an order the supplier cannot ship today)
  missed    sold out in your store, in stock at the supplier
            (you are turning away a sale the supplier can ship)

It needs Python 3.9+ and nothing else. It makes one request at a time, waits between requests,
backs off when Shopify asks it to (HTTP 429) and retries brief network errors. If a catalogue
cannot be read completely, it stops with an error instead of reporting on part of it.
Use it only for suppliers whose products you are authorized to sell.

A storefront shows whether a variant is available, not how many units are left. A brand's own
website stock is its direct-to-consumer stock: often the same warehouse that ships to dealers,
but not always. Treat each finding as a reason to check, and open both links to confirm it.

Exit status: 0 when the check ran (with or without findings), 2 when it could not run.

MIT licence. Made by SupplierMirror (https://suppliermirror.com), a Shopify app that runs this
check on a schedule and updates your Shopify stock for you.
"""

from __future__ import annotations

import argparse
import csv
import email.utils
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from typing import IO, Any, TypedDict
from urllib.parse import quote, urlparse

__version__ = "1.0.0"
USER_AGENT = f"shopify-oversell-check/{__version__} (+https://github.com/suppliermirror/shopify-oversell-check)"
APP_URL = "https://suppliermirror.com/?utm_source=github&utm_medium=cli&utm_campaign=oversell-check"

PAGE_SIZE = 250  # the most a Shopify storefront returns per page
MAX_PAGES = 40  # read up to 10,000 products per store
MIN_SKU = 4  # shorter SKUs collide too often to trust a match
GAP_SECONDS = 1.5  # pause between requests
MAX_GAP_SECONDS = 10.0  # the pause grows after each "slow down" reply, up to this
ATTEMPTS = 6  # tries per request before giving up
TIMEOUT_SECONDS = 30
MAX_RESPONSE_BYTES = 50 * 1024 * 1024
SHOWN_PER_SECTION = 25  # rows printed per section in the text report


class CheckError(Exception):
    """A problem to show the user as a plain message (exit status 2)."""


class Variant(TypedDict):
    sku: str
    product: str
    option: str
    available: bool
    price: str
    url: str


class Finding(TypedDict):
    sku: str
    product: str
    option: str
    your_price: str
    supplier_price: str
    your_url: str
    supplier_url: str


class Result(TypedDict):
    store_variants: int  # your variants with a usable SKU
    supplier_variants: int  # supplier variants with a usable SKU
    matched: int  # your variants whose SKU the supplier also sells
    ambiguous: int  # SKUs the supplier lists more than once with different stock (skipped)
    oversell: list[Finding]
    missed: list[Finding]


def _no_log(_msg: str) -> None:
    pass


def _stderr_log(msg: str) -> None:
    print(msg, file=sys.stderr)


def retry_after_seconds(value: str | None, default: float = 60.0, cap: float = 90.0) -> float:
    """Seconds to wait from a Retry-After header, which may be a number of seconds or an HTTP date."""
    seconds = default
    text = (value or "").strip()
    if text.isdigit():
        seconds = float(text)
    elif text:
        try:
            seconds = email.utils.parsedate_to_datetime(text).timestamp() - time.time()
        except (TypeError, ValueError, IndexError, OverflowError):
            seconds = default
    return max(1.0, min(seconds, cap))


class Fetcher:
    """Polite JSON fetcher: one request at a time, a pause between requests,
    back-off on HTTP 429 and retries on brief network or server errors."""

    def __init__(
        self,
        gap: float = GAP_SECONDS,
        log: Callable[[str], None] = _no_log,
        opener: Callable[..., Any] = urllib.request.urlopen,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.gap = gap
        self.log = log
        self._open = opener
        self._sleep = sleep
        self._clock = clock
        self._next_ok = 0.0

    def get_json(self, url: str) -> dict[str, Any] | None:
        """The JSON object at url, or None when the server answers with something else (a 404, an HTML page).

        Raises CheckError when the site refuses automated visitors or cannot be reached after ATTEMPTS tries.
        """
        host = urlparse(url).netloc
        problem = "no answer"
        for attempt in range(1, ATTEMPTS + 1):
            wait = self._next_ok - self._clock()
            if wait > 0:
                self._sleep(wait)
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            try:
                with self._open(request, timeout=TIMEOUT_SECONDS) as response:
                    body: bytes = response.read(MAX_RESPONSE_BYTES + 1)
            except urllib.error.HTTPError as e:
                self._next_ok = self._clock() + self.gap
                if e.code == 429:
                    pause = retry_after_seconds(e.headers.get("Retry-After") if e.headers else None)
                    self.gap = min(self.gap + GAP_SECONDS, MAX_GAP_SECONDS)
                    self._next_ok = self._clock() + pause
                    problem = "kept asking us to slow down (HTTP 429)"
                    self.log(f"  {host} asked us to slow down; waiting {pause:.0f}s")
                    continue
                if e.code in (401, 403):
                    raise CheckError(
                        f"{host} refused the request (HTTP {e.code}). "
                        "The site blocks automated visitors, so this check cannot read it."
                    ) from None
                if e.code >= 500:
                    problem = f"server error (HTTP {e.code})"
                    self._back_off(attempt, host, problem)
                    continue
                return None
            except (OSError, http.client.HTTPException) as e:  # URLError, timeouts, dropped connections
                problem = f"could not connect ({getattr(e, 'reason', e)})"
                self._back_off(attempt, host, problem)
                continue

            self._next_ok = self._clock() + self.gap
            if len(body) > MAX_RESPONSE_BYTES:
                raise CheckError(f"{host} sent an unexpectedly large response, so the check stopped.")
            try:
                data = json.loads(body)
            except ValueError:  # not JSON, or not text at all
                return None
            return data if isinstance(data, dict) else None
        raise CheckError(f"{host}: {problem}, even after {ATTEMPTS} tries. Try again later.")

    def _back_off(self, attempt: int, host: str, problem: str) -> None:
        pause = min(2.0**attempt, 30.0)
        self._next_ok = self._clock() + pause
        if attempt < ATTEMPTS:
            self.log(f"  {host}: {problem}; trying again in {pause:.0f}s")


def origin(site: str) -> str:
    """Normalise a store address to scheme://host[:port]: "Shop.com/collections/all" -> "https://shop.com"."""
    raw = site.strip()
    if not raw:
        raise CheckError("Give a website address, for example your-store.com.")
    if "://" not in raw:
        raw = "https://" + raw
    parsed = urlparse(raw)
    try:
        host, port = parsed.hostname, parsed.port
    except ValueError:  # e.g. a port above 65535
        host, port = None, None
    if parsed.scheme not in ("http", "https") or not host or "." not in host or not re.fullmatch(r"[\w.-]+", host):
        raise CheckError(f"Not a website address: {site}")
    return f"{parsed.scheme}://{host}" + (f":{port}" if port else "")


def catalogue(fetcher: Fetcher, site: str) -> list[dict[str, Any]]:
    """Every product the store publishes at /products.json.

    Raises CheckError rather than return part of a catalogue, because a partial
    catalogue would silently hide findings.
    """
    host = urlparse(site).netloc
    items: list[dict[str, Any]] = []
    for page in range(1, MAX_PAGES + 1):
        data = fetcher.get_json(f"{site}/products.json?limit={PAGE_SIZE}&page={page}")
        products = data.get("products") if data is not None else None
        if not isinstance(products, list):
            if page == 1:
                raise CheckError(
                    f"{host} did not return a Shopify catalogue. "
                    "Is it a Shopify store with its products visible to the public?"
                )
            raise CheckError(
                f"{host} stopped returning its catalogue after {len(items)} products, "
                "so the results would be incomplete. Try again later."
            )
        items.extend(p for p in products if isinstance(p, dict))
        fetcher.log(f"  {host}: {len(items)} products")
        if len(products) < PAGE_SIZE:
            return items
    fetcher.log(f"  {host}: stopped at {len(items):,} products, the most this check reads; the rest were not checked")
    return items


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def clean_text(value: object) -> str:
    """Text from a store, safe to print: control characters (newlines, terminal escape codes) removed."""
    return _CONTROL_CHARS.sub("", str(value if value is not None else "")).strip()


def clean_price(value: object) -> str:
    """A store's price as plain digits ("2399.00"), or "" when it is anything else."""
    text = clean_text(value)
    return text if re.fullmatch(r"\d+(?:\.\d+)?", text) else ""


def csv_cell(value: str) -> str:
    """Stop a spreadsheet from running a cell as a formula (CSV injection): prefix risky first characters with '."""
    return "'" + value if value.startswith(_FORMULA_START) else value


def sku_key(sku: str) -> str:
    """SKUs are compared without case, spaces or punctuation: "AB-12 3" matches "ab123"."""
    return re.sub(r"[^a-z0-9]", "", (sku or "").lower())


def variants(site: str, products: Iterable[dict[str, Any]], vendor: str | None = None) -> dict[str, list[Variant]]:
    """Variants with a usable SKU, grouped by normalised SKU. With vendor, only that vendor's products."""
    want = vendor.strip().casefold() if vendor and vendor.strip() else None
    out: dict[str, list[Variant]] = {}
    for product in products:
        if want is not None and str(product.get("vendor") or "").strip().casefold() != want:
            continue
        handle = clean_text(product.get("handle"))
        if not handle:
            continue
        title_text = clean_text(product.get("title")) or handle
        link = f"{site}/products/{quote(handle, safe='-_.~')}"
        for v in product.get("variants") or []:
            if not isinstance(v, dict):
                continue
            sku = clean_text(v.get("sku"))
            key = sku_key(sku)
            if len(key) < MIN_SKU:
                continue
            option = clean_text(v.get("title"))
            variant_id = clean_text(v.get("id"))
            out.setdefault(key, []).append(
                Variant(
                    sku=sku,
                    product=title_text,
                    option="" if option == "Default Title" else option,
                    available=v.get("available") is True,
                    price=clean_price(v.get("price")),
                    url=link + (f"?variant={variant_id}" if variant_id.isdigit() else ""),
                )
            )
    return out


def _price(value: str) -> float:
    try:
        return float(value)
    except ValueError:
        return 0.0


def _finding(mine: Variant, theirs: Variant) -> Finding:
    return Finding(
        sku=mine["sku"],
        product=mine["product"],
        option=mine["option"],
        your_price=mine["price"],
        supplier_price=theirs["price"],
        your_url=mine["url"],
        supplier_url=theirs["url"],
    )


def compare(store: dict[str, list[Variant]], supplier: dict[str, list[Variant]]) -> Result:
    """Pair your variants with the supplier's by SKU and list where availability disagrees.

    Every one of your listings with a matching SKU is checked. A SKU the supplier lists more than
    once with different availability is skipped and counted as ambiguous, because there is no way
    to tell which listing is yours.
    """
    oversell: list[Finding] = []
    missed: list[Finding] = []
    matched = ambiguous = 0
    for key, mine in store.items():
        theirs = supplier.get(key)
        if not theirs:
            continue
        if len({t["available"] for t in theirs}) > 1:
            ambiguous += 1
            continue
        for m in mine:
            matched += 1
            if m["available"] and not theirs[0]["available"]:
                oversell.append(_finding(m, theirs[0]))
            elif not m["available"] and theirs[0]["available"]:
                missed.append(_finding(m, theirs[0]))

    def order(f: Finding) -> tuple[float, str, str]:
        return (-_price(f["your_price"]), f["sku"], f["your_url"])  # most expensive first

    return Result(
        store_variants=sum(len(v) for v in store.values()),
        supplier_variants=sum(len(v) for v in supplier.values()),
        matched=matched,
        ambiguous=ambiguous,
        oversell=sorted(oversell, key=order),
        missed=sorted(missed, key=order),
    )


def print_report(store_site: str, supplier_site: str, r: Result, out: IO[str] | None = None) -> None:
    out = out or sys.stdout

    def say(line: str = "") -> None:
        print(line, file=out)

    say(f"\n{urlparse(store_site).netloc} vs {urlparse(supplier_site).netloc}")
    say(f"Matched {r['matched']} of your {r['store_variants']} variants with a SKU to the supplier's catalogue.")
    if r["ambiguous"]:
        say(f"Skipped {r['ambiguous']} SKUs that the supplier lists more than once with different stock.")
    say()
    if r["matched"] == 0:
        say("No SKUs matched. The check pairs products by SKU, so your SKUs need to match the supplier's.")
        return
    sections = (
        ("In stock in your store, sold out at the supplier", r["oversell"]),
        ("Sold out in your store, in stock at the supplier", r["missed"]),
    )
    for heading, rows in sections:
        say(f"{heading}: {len(rows)}")
        for x in rows[:SHOWN_PER_SECTION]:
            name = x["product"] + (f" ({x['option']})" if x["option"] else "")
            say(f"  - {x['sku']}  {name}  {x['your_price']}")
            say(f"      yours:    {x['your_url']}")
            say(f"      supplier: {x['supplier_url']}")
        if len(rows) > SHOWN_PER_SECTION:
            say(f"  ... and {len(rows) - SHOWN_PER_SECTION} more (use --csv for the full list)")
        say()
    if r["oversell"] or r["missed"]:
        say(f"SupplierMirror can run this check on a schedule and update your Shopify stock for you: {APP_URL}")
    else:
        say("Your store and the supplier agree on every matched product.")


def write_csv(r: Result, out: IO[str] | None = None) -> None:
    writer = csv.writer(out or sys.stdout)
    writer.writerow(["finding", "sku", "product", "option", "your_price", "supplier_price", "your_url", "supplier_url"])
    for kind, rows in (("oversell", r["oversell"]), ("missed", r["missed"])):
        for x in rows:
            cells = [x["sku"], x["product"], x["option"], x["your_price"], x["supplier_price"]]
            writer.writerow([kind, *map(csv_cell, cells), x["your_url"], x["supplier_url"]])


def write_json(store_site: str, supplier_site: str, r: Result, out: IO[str] | None = None) -> None:
    out = out or sys.stdout
    checked_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    payload = {"version": __version__, "store": store_site, "supplier": supplier_site, "checked_at": checked_at, **r}
    json.dump(payload, out, indent=2)
    print(file=out)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shopify-oversell-check",
        description="Find products your Shopify store still sells that your supplier has sold out.",
        epilog="Exit status: 0 when the check ran, 2 when it could not run.",
    )
    parser.add_argument("store", help="your store's address, e.g. your-store.com")
    parser.add_argument("supplier", help="the supplier's Shopify store address, e.g. brand.com")
    parser.add_argument("--vendor", help="only compare your products from this vendor (brand), as named in your store")
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="print the full result as JSON")
    output.add_argument("--csv", action="store_true", help="print every finding as CSV")
    parser.add_argument("-q", "--quiet", action="store_true", help="don't print progress to stderr")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    log = _no_log if args.quiet else _stderr_log
    try:
        store_site, supplier_site = origin(args.store), origin(args.supplier)
        if urlparse(store_site).netloc == urlparse(supplier_site).netloc:
            raise CheckError("The store and the supplier are the same address.")
        fetcher = Fetcher(log=log)
        log("Reading catalogues (one request at a time; large stores take a minute)...")
        store = variants(store_site, catalogue(fetcher, store_site), args.vendor)
        if args.vendor and not store:
            raise CheckError(
                f'None of your products from vendor "{args.vendor}" have a SKU this check can use. '
                "Check the vendor name is spelled as it is in your store."
            )
        supplier = variants(supplier_site, catalogue(fetcher, supplier_site))
    except CheckError as e:
        print(f"shopify-oversell-check: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Stopped.", file=sys.stderr)
        return 130

    result = compare(store, supplier)
    if args.json:
        write_json(store_site, supplier_site, result)
    elif args.csv:
        write_csv(result)
    else:
        print_report(store_site, supplier_site, result)
    return 0


def cli() -> None:
    """Console entry point: main(), but quiet when the output pipe closes early (e.g. `| head`)."""
    try:
        code = main()
        sys.stdout.flush()
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    cli()
