"""Tests for shopify-oversell-check. They use fakes for the network, so they run offline."""

from __future__ import annotations

import contextlib
import csv
import email.message
import email.utils
import io
import json
import os
import re
import sys
import time
import unittest
import urllib.error
import urllib.request
from typing import Any
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import oversell_check as oc

# ---------------------------------------------------------------- helpers


def product(handle: str, vendor: str, *rows: tuple[str, bool, str], option: str = "Default Title") -> dict[str, Any]:
    """A /products.json product with one variant per (sku, available, price) row."""
    return {
        "handle": handle,
        "title": handle.replace("-", " ").title(),
        "vendor": vendor,
        "variants": [
            {"id": i, "sku": sku, "available": available, "price": price, "title": option}
            for i, (sku, available, price) in enumerate(rows, 1)
        ],
    }


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self, n: int = -1) -> bytes:
        return self.body if n < 0 else self.body[:n]

    def __enter__(self) -> FakeResponse:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def http_error(code: int, headers: dict[str, str] | None = None) -> urllib.error.HTTPError:
    msg = email.message.Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return urllib.error.HTTPError("https://store.test/products.json", code, "error", msg, None)


class FakeOpener:
    """Plays back a list of outcomes: a dict or bytes is a response body, an exception is raised."""

    def __init__(self, *outcomes: object) -> None:
        self.outcomes = list(outcomes)
        self.requests: list[urllib.request.Request] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> FakeResponse:
        self.requests.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        body = outcome if isinstance(outcome, bytes) else json.dumps(outcome).encode()
        return FakeResponse(body)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


def make_fetcher(opener: FakeOpener, log: list[str] | None = None) -> tuple[oc.Fetcher, FakeClock]:
    clock = FakeClock()
    sink = log.append if log is not None else oc._no_log
    fetcher = oc.Fetcher(opener=opener, sleep=clock.sleep, clock=clock.monotonic, log=sink)
    return fetcher, clock


# ---------------------------------------------------------------- addresses and SKUs


class OriginTests(unittest.TestCase):
    def test_adds_https_and_drops_the_path(self) -> None:
        self.assertEqual(oc.origin("shop.example.com/collections/all"), "https://shop.example.com")

    def test_lowercases_and_keeps_scheme_and_port(self) -> None:
        self.assertEqual(oc.origin("  HTTP://Shop.Example.com:8080/x "), "http://shop.example.com:8080")

    def test_rejects_things_that_are_not_websites(self) -> None:
        for bad in (
            "",
            "   ",
            "localhost",
            "ftp://files.example.com",
            "https://",
            "shop.example.com:99999",
            "my shop.com",
        ):
            with self.subTest(bad=bad), self.assertRaises(oc.CheckError):
                oc.origin(bad)


class SkuKeyTests(unittest.TestCase):
    def test_ignores_case_spaces_and_punctuation(self) -> None:
        self.assertEqual(oc.sku_key("AB-12 3"), oc.sku_key("ab123"))
        self.assertEqual(oc.sku_key("ab.12/3_"), "ab123")


class RetryAfterTests(unittest.TestCase):
    def test_seconds(self) -> None:
        self.assertEqual(oc.retry_after_seconds("7"), 7.0)

    def test_http_date(self) -> None:
        when = email.utils.formatdate(time.time() + 30, usegmt=True)
        self.assertTrue(25 <= oc.retry_after_seconds(when) <= 31)

    def test_missing_or_unreadable_uses_the_default(self) -> None:
        self.assertEqual(oc.retry_after_seconds(None), 60.0)
        self.assertEqual(oc.retry_after_seconds("soon"), 60.0)

    def test_is_capped_and_never_below_one_second(self) -> None:
        self.assertEqual(oc.retry_after_seconds("3600"), 90.0)
        self.assertEqual(oc.retry_after_seconds("0"), 1.0)


# ---------------------------------------------------------------- fetching


class FetcherTests(unittest.TestCase):
    def test_returns_the_json_object_and_identifies_itself(self) -> None:
        opener = FakeOpener({"products": []})
        fetcher, _ = make_fetcher(opener)
        self.assertEqual(fetcher.get_json("https://store.test/products.json"), {"products": []})
        self.assertEqual(opener.requests[0].get_header("User-agent"), oc.USER_AGENT)

    def test_waits_between_requests(self) -> None:
        fetcher, clock = make_fetcher(FakeOpener({}, {}))
        fetcher.get_json("https://store.test/a")
        fetcher.get_json("https://store.test/b")
        self.assertEqual(clock.sleeps, [oc.GAP_SECONDS])

    def test_slows_down_on_429_and_honours_retry_after(self) -> None:
        log: list[str] = []
        fetcher, clock = make_fetcher(FakeOpener(http_error(429, {"Retry-After": "12"}), {"ok": True}), log)
        self.assertEqual(fetcher.get_json("https://store.test/x"), {"ok": True})
        self.assertEqual(clock.sleeps, [12.0])
        self.assertGreater(fetcher.gap, oc.GAP_SECONDS)
        self.assertIn("slow down", log[0])

    def test_429_with_an_http_date_does_not_crash(self) -> None:
        when = email.utils.formatdate(time.time() + 5, usegmt=True)
        fetcher, _ = make_fetcher(FakeOpener(http_error(429, {"Retry-After": when}), {"ok": True}))
        self.assertEqual(fetcher.get_json("https://store.test/x"), {"ok": True})

    def test_retries_server_errors_and_dropped_connections(self) -> None:
        opener = FakeOpener(http_error(503), urllib.error.URLError("reset"), TimeoutError(), {"ok": True})
        fetcher, clock = make_fetcher(opener)
        self.assertEqual(fetcher.get_json("https://store.test/x"), {"ok": True})
        self.assertEqual(clock.sleeps, [2.0, 4.0, 8.0])

    def test_gives_up_with_a_clear_error_after_every_attempt_fails(self) -> None:
        opener = FakeOpener(*[urllib.error.URLError("down") for _ in range(oc.ATTEMPTS)])
        fetcher, _ = make_fetcher(opener)
        with self.assertRaisesRegex(oc.CheckError, "even after"):
            fetcher.get_json("https://store.test/x")
        self.assertEqual(len(opener.requests), oc.ATTEMPTS)

    def test_refusal_is_reported_not_retried(self) -> None:
        opener = FakeOpener(http_error(403))
        fetcher, _ = make_fetcher(opener)
        with self.assertRaisesRegex(oc.CheckError, "blocks automated visitors"):
            fetcher.get_json("https://store.test/x")
        self.assertEqual(len(opener.requests), 1)

    def test_not_found_html_and_non_objects_return_none(self) -> None:
        for outcome in (http_error(404), b"<html>password</html>", b"\xff\xfe\x00", [1, 2]):
            with self.subTest(outcome=outcome):
                fetcher, _ = make_fetcher(FakeOpener(outcome))
                self.assertIsNone(fetcher.get_json("https://store.test/x"))

    def test_refuses_an_oversized_response(self) -> None:
        with mock.patch.object(oc, "MAX_RESPONSE_BYTES", 10):
            fetcher, _ = make_fetcher(FakeOpener(b'{"products": [1, 2, 3, 4]}'))
            with self.assertRaisesRegex(oc.CheckError, "large"):
                fetcher.get_json("https://store.test/x")


class CatalogueTests(unittest.TestCase):
    def test_reads_every_page_until_a_short_one(self) -> None:
        with mock.patch.object(oc, "PAGE_SIZE", 2):
            opener = FakeOpener({"products": [{"a": 1}, {"a": 2}]}, {"products": [{"a": 3}]})
            fetcher, _ = make_fetcher(opener)
            self.assertEqual(len(oc.catalogue(fetcher, "https://store.test")), 3)
        self.assertEqual(
            [r.full_url for r in opener.requests],
            ["https://store.test/products.json?limit=2&page=1", "https://store.test/products.json?limit=2&page=2"],
        )

    def test_a_site_that_is_not_a_shopify_store(self) -> None:
        fetcher, _ = make_fetcher(FakeOpener(http_error(404)))
        with self.assertRaisesRegex(oc.CheckError, "did not return a Shopify catalogue"):
            oc.catalogue(fetcher, "https://store.test")

    def test_never_reports_on_part_of_a_catalogue(self) -> None:
        with mock.patch.object(oc, "PAGE_SIZE", 2):
            fetcher, _ = make_fetcher(FakeOpener({"products": [{"a": 1}, {"a": 2}]}, b"<html>error</html>"))
            with self.assertRaisesRegex(oc.CheckError, "incomplete"):
                oc.catalogue(fetcher, "https://store.test")

    def test_says_so_when_it_stops_at_the_page_limit(self) -> None:
        log: list[str] = []
        with mock.patch.object(oc, "PAGE_SIZE", 1), mock.patch.object(oc, "MAX_PAGES", 2):
            fetcher, _ = make_fetcher(FakeOpener({"products": [{"a": 1}]}, {"products": [{"a": 2}]}), log)
            self.assertEqual(len(oc.catalogue(fetcher, "https://store.test")), 2)
        self.assertIn("were not checked", log[-1])


# ---------------------------------------------------------------- matching


class VariantsTests(unittest.TestCase):
    def test_skips_short_skus_and_products_without_a_handle(self) -> None:
        products = [product("a", "B", ("A1", True, "1")), {"title": "x", "variants": [{"sku": "LONGSKU"}]}]
        self.assertEqual(oc.variants("https://s.test", products), {})

    def test_vendor_filter_ignores_case_and_spaces(self) -> None:
        products = [
            product("rig", " Brand ", ("RIG-1000", True, "9")),
            product("mat", "Other", ("MAT-2000", True, "1")),
        ]
        self.assertEqual(list(oc.variants("https://s.test", products, vendor="brand")), ["rig1000"])

    def test_names_the_option_and_builds_the_variant_link(self) -> None:
        v = oc.variants("https://s.test", [product("shoe", "B", ("SHOE-42", True, "80.00"), option="42 / Black")])
        self.assertEqual(v["shoe42"][0]["option"], "42 / Black")
        self.assertEqual(v["shoe42"][0]["url"], "https://s.test/products/shoe?variant=1")

    def test_keeps_every_listing_of_a_repeated_sku(self) -> None:
        products = [product("a", "B", ("SKU-1000", True, "1")), product("b", "B", ("sku1000", False, "1"))]
        self.assertEqual(len(oc.variants("https://s.test", products)["sku1000"]), 2)


class UntrustedStoreDataTests(unittest.TestCase):
    """Product data comes from someone else's store, so it must not reach the terminal or a spreadsheet raw."""

    def test_control_characters_are_removed(self) -> None:
        p = product("rig", "B", ("RIG-\x1b[2J1000", True, "9.00"), option="Large\r\nfake line")
        p["title"] = "Rig\x1b]0;owned\x07 Pro\x9b"
        v = oc.variants("https://s.test", [p])["rig2j1000"][0]  # the escape byte is gone; "[2J" is now plain text
        self.assertEqual((v["sku"], v["product"], v["option"]), ("RIG-[2J1000", "Rig]0;owned Pro", "Largefake line"))

    def test_prices_must_be_plain_numbers(self) -> None:
        self.assertEqual(oc.clean_price("2399.00"), "2399.00")
        for bad in ("=1+1", "-5", "1e9", "", None, "12,50"):
            with self.subTest(bad=bad):
                self.assertEqual(oc.clean_price(bad), "")

    def test_links_are_built_from_clean_parts(self) -> None:
        p = product("rig pro", "B", ("RIG-1000", True, "1"))
        p["variants"][0]["id"] = "1; rm -rf"
        self.assertEqual(oc.variants("https://s.test", [p])["rig1000"][0]["url"], "https://s.test/products/rig%20pro")

    def test_csv_cells_cannot_run_as_formulas(self) -> None:
        for risky in ('=HYPERLINK("x")', "+1", "-2", "@SUM(A1)", "\tx"):
            with self.subTest(risky=risky):
                self.assertEqual(oc.csv_cell(risky), "'" + risky)
        self.assertEqual(oc.csv_cell("Example Training Rig"), "Example Training Rig")


class CompareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.store = oc.variants(
            "https://store.test",
            [
                product("rig", "Brand", ("RIG-1000", True, "900.00")),
                product("bench", "Brand", ("BEN-5000", True, "300.00")),
                product("mat", "Brand", ("MAT-2000", False, "50.00")),
                product("bar", "Brand", ("BAR-3000", True, "200.00")),
                product("rope", "Brand", ("ROPE-6000", True, "20.00")),
            ],
        )
        self.supplier = oc.variants(
            "https://supplier.test",
            [
                product("rig", "Brand", ("rig1000", False, "880.00")),
                product("bench", "Brand", ("BEN-5000", False, "290.00")),
                product("mat", "Brand", ("MAT-2000", True, "45.00")),
                product("bar", "Brand", ("BAR-3000", True, "190.00")),
                product("rope-a", "Brand", ("ROPE-6000", True, "15.00")),
                product("rope-b", "Brand", ("ROPE-6000", False, "15.00")),
            ],
        )

    def test_finds_oversell_and_missed_most_expensive_first(self) -> None:
        r = oc.compare(self.store, self.supplier)
        self.assertEqual([x["sku"] for x in r["oversell"]], ["RIG-1000", "BEN-5000"])
        self.assertEqual([x["sku"] for x in r["missed"]], ["MAT-2000"])
        self.assertEqual(r["oversell"][0]["supplier_url"], "https://supplier.test/products/rig?variant=1")

    def test_skips_skus_the_supplier_lists_twice_with_different_stock(self) -> None:
        r = oc.compare(self.store, self.supplier)
        self.assertEqual(r["ambiguous"], 1)
        self.assertEqual(r["matched"], 4)

    def test_reports_each_of_your_listings_of_the_same_sku(self) -> None:
        store = oc.variants(
            "https://store.test",
            [product("rig", "B", ("RIG-1000", True, "900")), product("rig-2", "B", ("RIG-1000", True, "950"))],
        )
        r = oc.compare(store, oc.variants("https://supplier.test", [product("rig", "B", ("RIG-1000", False, "1"))]))
        self.assertEqual([x["your_price"] for x in r["oversell"]], ["950", "900"])


# ---------------------------------------------------------------- command line


STORE = "https://store.test"
SUPPLIER = "https://supplier.test"
CATALOGUES = {
    STORE: [product("rig", "Brand", ("RIG-1000", True, "900.00")), product("mat", "Brand", ("MAT-2000", False, "50"))],
    SUPPLIER: [
        product("rig", "Brand", ("RIG-1000", False, "880.00")),
        product("mat", "Brand", ("MAT-2000", True, "45")),
    ],
}


def run(*argv: str, catalogues: dict[str, list[dict[str, Any]]] | None = None) -> tuple[int, str, str]:
    books = CATALOGUES if catalogues is None else catalogues
    out, err = io.StringIO(), io.StringIO()

    def fake_catalogue(_fetcher: oc.Fetcher, site: str) -> list[dict[str, Any]]:
        if site not in books:
            raise oc.CheckError(f"{site} did not return a Shopify catalogue.")
        return books[site]

    with contextlib.ExitStack() as stack:  # one context manager per line keeps Python 3.9 happy
        stack.enter_context(mock.patch.object(oc, "catalogue", side_effect=fake_catalogue))
        stack.enter_context(contextlib.redirect_stdout(out))
        stack.enter_context(contextlib.redirect_stderr(err))
        code = oc.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CommandLineTests(unittest.TestCase):
    def test_text_report(self) -> None:
        code, out, _ = run("store.test", "supplier.test", "--quiet")
        self.assertEqual(code, 0)
        self.assertIn("Matched 2 of your 2 variants", out)
        self.assertIn("In stock in your store, sold out at the supplier: 1", out)
        self.assertIn("RIG-1000", out)
        self.assertIn(oc.APP_URL, out)

    def test_quiet_keeps_stderr_empty_and_progress_goes_to_stderr(self) -> None:
        self.assertEqual(run("store.test", "supplier.test", "--quiet")[2], "")
        code, out, err = run("store.test", "supplier.test")
        self.assertEqual(code, 0)
        self.assertIn("Reading catalogues", err)
        self.assertNotIn("Reading catalogues", out)

    def test_csv(self) -> None:
        code, out, _ = run("store.test", "supplier.test", "--csv", "-q")
        self.assertEqual(code, 0)
        rows = list(csv.reader(io.StringIO(out)))
        self.assertEqual(rows[0][:3], ["finding", "sku", "product"])
        self.assertEqual([(r[0], r[1]) for r in rows[1:]], [("oversell", "RIG-1000"), ("missed", "MAT-2000")])

    def test_csv_neutralises_a_formula_in_a_product_name(self) -> None:
        store = [product("rig", "B", ("RIG-1000", True, "900.00"))]
        store[0]["title"] = '=HYPERLINK("https://evil.test","Click")'
        books = {STORE: store, SUPPLIER: [product("rig", "B", ("RIG-1000", False, "880.00"))]}
        code, out, _ = run("store.test", "supplier.test", "--csv", "-q", catalogues=books)
        self.assertEqual(code, 0)
        self.assertEqual(list(csv.reader(io.StringIO(out)))[1][2], "'" + store[0]["title"])

    def test_json(self) -> None:
        code, out, _ = run("store.test", "supplier.test", "--json", "-q")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual((data["store"], data["supplier"], data["version"]), (STORE, SUPPLIER, oc.__version__))
        self.assertEqual([x["sku"] for x in data["oversell"]], ["RIG-1000"])

    def test_no_findings(self) -> None:
        same = {STORE: CATALOGUES[STORE], SUPPLIER: CATALOGUES[STORE]}
        code, out, _ = run("store.test", "supplier.test", "-q", catalogues=same)
        self.assertEqual(code, 0)
        self.assertIn("agree on every matched product", out)
        self.assertNotIn(oc.APP_URL, out)

    def test_errors_exit_2_with_a_plain_message(self) -> None:
        for argv, message in (
            (("store.test", "store.test"), "same address"),
            (("store.test", "elsewhere.test"), "did not return a Shopify catalogue"),
            (("store.test", "supplier.test", "--vendor", "Nobody"), 'vendor "Nobody"'),
            (("not a site", "supplier.test"), "Not a website address"),
        ):
            with self.subTest(argv=argv):
                code, out, err = run(*argv, "-q")
                self.assertEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn(message, err)


class PackagingTests(unittest.TestCase):
    def test_version_matches_pyproject(self) -> None:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, "pyproject.toml"), encoding="utf-8") as f:
            match = re.search(r'^version = "([^"]+)"', f.read(), re.M)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.group(1), oc.__version__)


if __name__ == "__main__":
    unittest.main()
