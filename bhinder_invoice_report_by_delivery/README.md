# Invoice PDF Grouped by Delivery Order (`bhinder_invoice_report_by_delivery`)

> An independently developed demonstration inspired by public Odoo community discussions.
> It is not a client project and uses no client data.

Prints customer invoices and credit notes with one section per delivery order, for **Odoo 20.0 Community**.
Tested only on Odoo 20.0 Community; no other version or edition is claimed. Licence: AGPL-3.

## The problem

A customer who receives an order in several deliveries wants to see which delivery each invoice line belongs to, so
that they can check it against their delivery notes. Odoo 20 Community prints one flat list of lines. The question
comes up on the public Odoo forum
([228922](https://www.odoo.com/forum/help-1/add-delivery-reference-to-pdf-invoice-228922),
[270788](https://www.odoo.com/forum/help-1/reference-delivery-in-invoice-270788),
[210971](https://www.odoo.com/forum/help-1/how-to-add-related-quotation-number-and-delivery-number-to-inovice-210971)).
OCA has `account_invoice_report_grouped_by_picking` up to 19.0; there was no 20.0 version when this was written
(2026-12-23).

## What it does

With the company setting on, the invoice PDF has one section per delivery order, headed by the picking name and
its done date:

| Invoice line is linked to | It is printed |
|---|---|
| exactly one picking | under that picking |
| several pickings | under **Several deliveries**, with each picking and its quantity listed under the line |
| no picking (services, manual lines, down payments) | under **Other lines** |

- Lines are never split. Subtotals, taxes and totals are the standard ones.
- Credit notes made from returns show the return pickings the same way.
- Sections and notes typed on the invoice are kept: every section or subsection starts a block and the grouping is
  done inside each block (delivery headings repeat per block). A note stays right after the line it follows.
- Vendor bills are not changed. With the setting off, the PDF is the standard one.

How the invoice lines are linked to deliveries: by OCA `sale_stock_picking_invoice_link` (which fills the stock
moves of each invoice line when the invoice is created from a sale order). This addon only reads that link.

## Install

| Module | Source |
|---|---|
| `sale_stock` | Odoo 20.0 Community |
| `sale_stock_picking_invoice_link`, `stock_picking_invoice_link` | [OCA stock-logistics-workflow](https://github.com/OCA/stock-logistics-workflow/tree/20.0), branch 20.0 (tested at `5814e94`) |

1. Add OCA stock-logistics-workflow 20.0, and the folder that contains this addon, to the server's `addons_path`.
2. Install *Invoice PDF Grouped by Delivery Order*. This installs the two OCA modules.
3. Install Odoo's **Sales** app and Invoicing if they are not installed yet; the addon depends only on `sale_stock`.

## Configure

*Settings > Invoicing > Customer Invoices > Group invoice lines by delivery* (per company, default off).
Print any customer invoice or credit note as usual.

## Demo

The demo data (loaded only with demo data) has a fictional customer, *Willow Office Furnishings*, and order
`DEMO-BDR-0001`, delivered in two pickings and invoiced once. The setting is switched on for the demo company.

| Product | Ordered | Delivered | Printed under |
|---|---|---|---|
| Standing Desk | 6 | 4 in the first picking, 2 in the backorder | Several deliveries |
| Task Chair | 4 | 4 in the first picking | the first picking |
| Desk Setup Service | 1 | (service) | Other lines |

```sh
odoo-bin -d <new_db> -i bhinder_invoice_report_by_delivery --stop-after-init
```

## Screenshots

Rendered from the demo invoice with wkhtmltopdf inside the dev container (fictional data only; the logo and
company address are Odoo's defaults).

**1. The invoice with the setting on.**

![Invoice grouped by delivery](static/description/01-invoice-by-delivery.png)

**2. The "Several deliveries" section,** with the quantity per picking under the line.

![Several deliveries](static/description/02-several-deliveries.png)

**3. The same invoice with the setting off:** the standard layout.

![Standard invoice](static/description/03-setting-off-standard.png)

A screenshot of the settings form is not included (no scripted browser was used for this addon).

## Tests and checks

18 automated tests (`TransactionCase`, `post_install`), run on Odoo 20.0 Community:

| File | Tests | Covers |
|---|---|---|
| `test_invoice_by_delivery.py` | 12 | Grouping data: setting off and its default, one picking, a backorder with two separate invoices, one invoice covering two deliveries, a service line, a manual line without a sale link, unchanged totals, user sections and notes, vendor bills, a credit note from a return, the setting per company |
| `test_invoice_by_delivery_report.py` | 6 | Rendered HTML (`_render_qweb_html`): setting off equals the standard layout, one picking, two invoices, "Several deliveries" with quantities and "Other lines", a credit note, vendor bills |

Results, 2026-12-23, fresh databases, Odoo 20.0 Community (Odoo's summary line counts the 18 addon tests plus two
`web` JavaScript suites it adds to the run, hence 20):

- With demo data: `0 failed, 0 error(s) of 20 tests`.
- With `--without-demo`: `0 failed, 0 error(s) of 20 tests`.
- Installed next to `bhinder_sale_credit_approval` (102 + 18 addon tests counted by Odoo's per-module statistics):
  `0 failed, 0 error(s) of 106 tests`.
- OCA `stock_picking_invoice_link` and `sale_stock_picking_invoice_link` (15 tests of their own) also pass here.
- Uninstalling the addon leaves the standard invoice PDF rendering (checked on the demo invoice).
- Lint: ruff and pylint-odoo (`--valid-odoo-versions=18.0,20.0`) clean.

Run the tests on a new database:

```sh
odoo-bin -d <new_test_db> -i bhinder_invoice_report_by_delivery \
  --test-tags /bhinder_invoice_report_by_delivery --stop-after-init
```

## Limitations

- Only Odoo 20.0 Community has been tested. It has not been used on a production database.
- Depends on OCA's link between invoice lines and stock moves. A line that OCA does not link (for example an
  invoice not created from a sale order) is printed under *Other lines*. Credit notes made with *Reverse* instead of
  from the sale order were not tested.
- The quantity listed per picking is the done quantity of the linked stock moves; it can differ from the invoiced
  quantity if the invoice line was edited.
- Not covered: vendor bills, lot/serial numbers, Studio, localized layouts, EDI, splitting a line's quantity across
  sections.
