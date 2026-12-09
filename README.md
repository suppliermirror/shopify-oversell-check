<p align="center">
  <img src="docs/banner.png" width="100%" alt="shopify-oversell-check by SupplierMirror: find what you sell that your supplier sold out. Example terminal output listing 31 products in stock in your store but sold out at the supplier.">
</p>

<p align="center">
  <a href="https://github.com/suppliermirror/shopify-oversell-check/actions/workflows/test.yml"><img alt="Tests" src="https://github.com/suppliermirror/shopify-oversell-check/actions/workflows/test.yml/badge.svg"></a>
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-0d1626?labelColor=05080e">
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-0d1626?labelColor=05080e">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-ffcf33?labelColor=05080e"></a>
</p>

# shopify-oversell-check

Find the products your Shopify store still sells that your supplier has already sold out.

When a supplier or brand ships orders for you, the stock number in your store is a guess about their warehouse. This script compares your store with your supplier's Shopify store and lists every product where the two disagree.

```
$ shopify-oversell-check your-store.com supplier-brand.com --vendor "Supplier Brand"

your-store.com vs supplier-brand.com
Matched 151 of your 312 variants with a SKU to the supplier's catalogue.

In stock in your store, sold out at the supplier: 31
  - AB-1234  Example Training Rig  2399.00
      yours:    https://your-store.com/products/example-training-rig?variant=111
      supplier: https://supplier-brand.com/products/training-rig?variant=222
  ...

Sold out in your store, in stock at the supplier: 4
  ...
```

(Example output. The store names, products and prices are made up.)

## What it finds

- **Oversell:** in stock in your store, sold out at the supplier. You can take an order the supplier cannot ship today.
- **Missed:** sold out in your store, in stock at the supplier. You are turning away a sale the supplier can ship.

Each finding has both links, so you can open the two pages and check it yourself. The most expensive products come first.

## What you need

- Python 3.9 or newer. There is nothing else to install.
- Both stores run on Shopify and show their products to the public.
- Your products use the same SKUs as the supplier's. Case, spaces and punctuation are ignored, so `AB-12 3` matches `ab123`.

## How to use it

Install it as a command with [pipx](https://pipx.pypa.io):

```
pipx install git+https://github.com/suppliermirror/shopify-oversell-check
shopify-oversell-check YOUR-STORE.com SUPPLIER.com
```

Or run the single file without installing anything:

```
git clone https://github.com/suppliermirror/shopify-oversell-check
cd shopify-oversell-check
python3 oversell_check.py YOUR-STORE.com SUPPLIER.com
```

| Option | What it does |
|---|---|
| `--vendor "Brand"` | Compare only your products from this vendor, named as in your store. Use it when you sell many brands. |
| `--csv > findings.csv` | Write every finding to a spreadsheet file. |
| `--json` | Print the full result as JSON. |
| `-q`, `--quiet` | Don't print progress. Useful in scheduled jobs. |

Progress goes to stderr and results to stdout, so `--csv` and `--json` output can be piped or saved as they are. The exit status is 0 when the check ran (with or without findings) and 2 when it could not run, with the reason on stderr.

## How it reads the stores

Every Shopify storefront publishes its catalogue at `/products.json`. The script reads that public catalogue from both stores and matches variants by SKU.

- It makes one request at a time and waits 1.5 seconds between requests.
- When Shopify asks it to slow down (HTTP 429), it waits as long as asked (up to 90 seconds) and keeps a longer gap afterwards.
- It retries brief network and server errors a few times.
- If a catalogue can't be read completely, it stops with an error instead of reporting on part of it.
- It identifies itself as `shopify-oversell-check/1.0.0`. It does not log in, submit forms or collect personal data.

## Limits

- A storefront shows whether a variant is available, not how many units are left.
- A brand's own website shows its direct-to-consumer stock. That is often the same warehouse that ships dealer orders, but not always. Open both links before you change anything.
- Products hidden from a store's online sales channel are not in its public catalogue, so they are not compared.
- If the supplier uses one SKU on several variants with different stock, that SKU is skipped and counted, because there is no way to tell which variant is yours.
- It reads up to 10,000 products per store.
- Stores that block automated visitors cannot be read.
- Use it only for suppliers whose products you are authorized to sell.

## Check every day, automatically

This script tells you what is wrong today. [SupplierMirror](https://suppliermirror.com/?utm_source=github&utm_medium=readme&utm_campaign=oversell-check) runs the same kind of check on a schedule and updates your Shopify stock when a supplier sells out or restocks. It works with suppliers on Shopify and with suppliers that have only a website. It is [free on the Shopify App Store](https://apps.shopify.com/suppliermirror?utm_source=github&utm_medium=readme&utm_campaign=oversell-check) for up to 10 products.

## Development

The tests run offline against fake stores.

```
python3 -m unittest discover -s tests -v
ruff check . && ruff format --check . && mypy
```

Issues and pull requests are welcome.

## Licence

MIT. See [LICENSE](LICENSE).

---

<p>
  <a href="https://suppliermirror.com/?utm_source=github&utm_medium=readme&utm_campaign=oversell-check"><img src="docs/logo.svg" width="20" height="20" alt="" align="absmiddle"></a>
  Made by <a href="https://suppliermirror.com/?utm_source=github&utm_medium=readme&utm_campaign=oversell-check">SupplierMirror</a>, stock sync for Shopify stores.
</p>
