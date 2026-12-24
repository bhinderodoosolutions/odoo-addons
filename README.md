# Bhinder Odoo Solutions: Odoo addons (20.0)

[![ci](https://github.com/bhinderodoosolutions/odoo-addons/actions/workflows/ci.yml/badge.svg?branch=20.0)](https://github.com/bhinderodoosolutions/odoo-addons/actions/workflows/ci.yml)

Odoo addons by Bhinder Odoo Solutions, in the OCA layout: each top-level folder is one addon.
Branch `20.0` targets **Odoo 20.0 Community**; no other version or edition is claimed.

> An independently developed demonstration inspired by public Odoo community discussions.
> It is not a client project and uses no client data.

## Addons

| Addon | Version | Summary |
|---|---|---|
| [`bhinder_sale_credit_approval`](bhinder_sale_credit_approval/) | 20.0.1.0.0 | Request, approve and audit credit-limit overrides on sales orders, on top of OCA Financial Risk |
| [`bhinder_invoice_report_by_delivery`](bhinder_invoice_report_by_delivery/) | 20.0.1.0.0 | Customer invoice PDF grouped by delivery order, on top of OCA's invoice-to-picking link |

Each addon's README explains the problem it solves, how it works, its limits and its tests.

Case study: [credit hold and approval for sales orders](docs/case-studies/credit-hold-approval.md) (demo, not client
work).

## Install

1. Get Odoo 20.0 Community and the OCA repositories listed in [`oca_dependencies.txt`](oca_dependencies.txt)
   ([OCA/credit-control](https://github.com/OCA/credit-control/tree/20.0) and
   [OCA/stock-logistics-workflow](https://github.com/OCA/stock-logistics-workflow/tree/20.0), branch 20.0).
2. Clone this repository and add its root folder, and the OCA checkouts, to the server's `addons_path`:

   ```
   git clone -b 20.0 https://github.com/bhinderodoosolutions/odoo-addons.git
   odoo-bin --addons-path=<odoo>/addons,<path>/credit-control,<path>/stock-logistics-workflow,<path>/odoo-addons ...
   ```

3. Update the apps list and install the addon. Configuration is in the addon's README.

## Development

- Lint: `pre-commit run --all-files` (ruff and pylint-odoo, see [`.pre-commit-config.yaml`](.pre-commit-config.yaml)).
- Tests: CI installs each addon on a fresh database with Odoo 20.0 and the tested OCA commit, and runs its tests
  ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)).

## Licence

[AGPL-3.0](LICENSE). The addons depend on Odoo Community (LGPL-3) and OCA modules (AGPL-3); no Odoo or OCA code
is copied here.
