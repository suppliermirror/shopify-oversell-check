<p align="center">
  <a href="https://apps.shopify.com/suppliermirror?utm_source=github&utm_medium=readme&utm_campaign=oversell-check&utm_content=banner"><img src="docs/banner.png" width="100%" alt="shopify-oversell-check by SupplierMirror: find what you sell that your supplier sold out. Example output listing 31 products in stock in your store but sold out at the supplier."></a>
</p>

<p align="center">
  <a href="https://apps.shopify.com/suppliermirror?utm_source=github&utm_medium=readme&utm_campaign=oversell-check&utm_content=badge-top"><img src="docs/shopify-app-store-badge.svg" height="44" alt="SupplierMirror is available on the Shopify App Store"></a>
</p>

<p align="center">
  <a href="https://suppliermirror.com/?utm_source=github&utm_medium=readme&utm_campaign=oversell-check">Website</a>&nbsp;&nbsp;·&nbsp;&nbsp;<a href="https://www.youtube.com/watch?v=ctzqSLzjoFM">2-minute demo</a>&nbsp;&nbsp;·&nbsp;&nbsp;<a href="https://suppliermirror.com/guides/?utm_source=github&utm_medium=readme&utm_campaign=oversell-check">Guides</a>
  <br><br>
  <a href="https://github.com/suppliermirror/shopify-oversell-check/actions/workflows/test.yml"><img alt="Tests" src="https://github.com/suppliermirror/shopify-oversell-check/actions/workflows/test.yml/badge.svg"></a>
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-0d1626?labelColor=05080e">
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-0d1626?labelColor=05080e">
  <a href="LICENSE"><img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-ffcf33?labelColor=05080e"></a>
</p>

## How it works

<img src="docs/how-it-works.png" width="100%" alt="Your store and your supplier's store side by side, matched by SKU. AB-1234 Training Rig is in stock in your store but sold out at the supplier, reported as an oversell. MT-0410 Yoga Mat is sold out in your store but in stock at the supplier, reported as a missed sale.">

## Run it

```
pipx install git+https://github.com/suppliermirror/shopify-oversell-check
shopify-oversell-check your-store.com supplier.com
```

Needs Python 3.9+ and nothing else. Both stores must be on Shopify and use the same SKUs. No install: `python3 oversell_check.py your-store.com supplier.com`

| Option | What it does |
|---|---|
| `--vendor "Brand"` | Only your products from this vendor |
| `--csv > findings.csv` | Save the findings for a spreadsheet |
| `--json` | The full result as JSON |
| `-q` | No progress output, for scheduled jobs |

<details>
<summary><b>How it reads the stores</b></summary>

Every Shopify storefront publishes its catalogue at `/products.json`. The script reads that public catalogue from both stores and matches variants by SKU, ignoring case, spaces and punctuation.

- One request at a time, 1.5 seconds apart.
- When Shopify asks it to slow down (HTTP 429), it waits as long as asked, up to 90 seconds.
- It retries brief network and server errors.
- If a catalogue can't be read completely, it stops with an error instead of reporting on part of it.
- It identifies itself as `shopify-oversell-check/1.0.0`. It does not log in, submit forms or collect personal data.

</details>

<details>
<summary><b>Limits</b></summary>

- A storefront shows whether a variant is available, not how many units are left.
- A brand's own website shows its direct-to-consumer stock. That is often the warehouse that ships dealer orders, but not always, so open both links before you change anything.
- Products hidden from a store's online channel are not in its public catalogue.
- If the supplier uses one SKU on several variants with different stock, that SKU is skipped and counted.
- Up to 10,000 products per store. Stores that block automated visitors can't be read.
- Use it only for suppliers whose products you are authorized to sell.

</details>

<details>
<summary><b>Output and exit status</b></summary>

Progress goes to stderr and results to stdout, so `--csv` and `--json` output can be piped or saved as it is. Text from the stores is cleaned before it is printed, and CSV cells that a spreadsheet would run as a formula are escaped. The exit status is 0 when the check ran and 2 when it could not, with the reason on stderr.

</details>

<details>
<summary><b>Development</b></summary>

The tests run offline against fake stores.

```
python3 -m unittest discover -s tests -v
ruff check . && ruff format --check . && mypy
```

Issues and pull requests are welcome. MIT licence, see [LICENSE](LICENSE).

</details>

<br>

<a href="https://apps.shopify.com/suppliermirror?utm_source=github&utm_medium=readme&utm_campaign=oversell-check&utm_content=app-card"><img src="docs/suppliermirror.png" width="100%" alt="SupplierMirror, a Shopify app: your stock follows your suppliers. Ceramic Mug sold out at the supplier, so its Shopify quantity changed from 10 to 0, with an Undo."></a>

This script shows what is wrong today. **[SupplierMirror](https://apps.shopify.com/suppliermirror?utm_source=github&utm_medium=readme&utm_campaign=oversell-check&utm_content=text)** checks your suppliers on a schedule and updates your Shopify stock for you, including suppliers that only have a website, for products you're authorized to sell.

<p align="center">
  <a href="https://www.youtube.com/watch?v=ctzqSLzjoFM"><img src="docs/demo.png" width="72%" alt="Watch the 2-minute SupplierMirror demo on YouTube"></a>
</p>

<p align="center">
  <a href="https://apps.shopify.com/suppliermirror?utm_source=github&utm_medium=readme&utm_campaign=oversell-check&utm_content=badge-bottom"><img src="docs/shopify-app-store-badge.svg" height="44" alt="SupplierMirror is available on the Shopify App Store"></a>
</p>

<p align="center">
  <a href="https://suppliermirror.com/?utm_source=github&utm_medium=readme&utm_campaign=oversell-check"><img src="docs/logo.svg" width="22" height="22" alt="SupplierMirror"></a>
</p>
