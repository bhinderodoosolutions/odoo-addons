# Sale Credit Hold Approval (`bhinder_sale_credit_approval`)

> An independently developed demonstration inspired by public Odoo community discussions.
> It is not a client project and uses no client data.

Credit hold and approval for sales orders, on top of OCA Financial Risk, for **Odoo 20.0 Community**.
Tested only on Odoo 20.0 Community; no other version or edition is claimed. Licence: AGPL-3.

## The problem

B2B companies that sell on credit terms want an order for a customer over its credit limit to be **held and
approved by credit control**, not just flagged.

- Odoo 20 Community shows a warning on the quotation, but the salesperson can still confirm and the warehouse can
  still ship.
- The usual public answers rely on Studio and the Approvals app (Enterprise), or point to OCA.
- OCA's `sale_financial_risk` adds a real block, but the salesperson hits a dead end: a popup whose only way
  forward is a manager's *Continue* button. There is no request, no notification to credit control, and no
  record of who approved what or why.

**Before** (standard Odoo; with OCA the "Yes" branch becomes a hard stop that a manager clears by hand):

```mermaid
flowchart LR
  Q[Salesperson builds quotation] --> W{Over credit limit?}
  W -- "No" --> C[Confirm]
  W -- "Yes: warning banner only" --> C
  C --> D[Warehouse ships] --> I[Invoice] --> F[Finance discovers exposure at follow-up]
```

**After** (with this addon):

```mermaid
flowchart LR
  Q[Quotation] --> X{Exposure + order > limit,<br/>or overdue?}
  X -- No --> C[Confirm] --> D[Deliver]
  X -- Yes --> R[Salesperson: Request credit approval + reason]
  R --> P[Order on HOLD: approval Pending<br/>Activity for Credit Controller]
  P --> A{Credit Controller decides}
  A -- Reject + reason --> N[Salesperson notified; may revise or re-request]
  A -- Approve, valid N days, up to amount --> OK[Salesperson notified]
  OK --> C2[Confirm passes for THIS order and amount] --> D2[Delivery of this order allowed]
```

## Standard first, then a thin custom layer

The credit limit, the confirmation block and the delivery block are standard OCA configuration. The addon only adds
what neither standard Odoo nor OCA provides.

| Requirement | Delivered by |
|---|---|
| Per-customer credit limit; exposure including open orders and overdue invoices | OCA `account_financial_risk` / `sale_financial_risk` (configuration) |
| Block confirmation over the limit | OCA `sale_financial_risk` (configuration) |
| Block deliveries for customers at risk | OCA `stock_financial_risk` (configuration) |
| Request approval from the block, with a reason | **This addon** |
| Hold state visible on the order and in lists | **This addon** |
| To-do for the credit controller; salesperson notified of the decision | **This addon** (standard activities and chatter) |
| An approval for one order, capped in amount and time | **This addon** |
| An approved order can ship although the customer is over its limit | **This addon** |
| Audit trail and approvals report | **This addon** |

## What it adds

1. **Request:** OCA's "risk exceeded" popup gets a *Request Credit Approval* button with a mandatory reason. The
   quotation goes on credit hold.
2. **Notify:** the configured credit approval responsible gets a to-do activity on the request.
3. **Decide:** a Financial Risk Manager approves, or rejects with a mandatory note. Requesters can never decide on
   their own request. The salesperson is notified in the order chatter.
4. **Confirm:** an approval lets *that* order be confirmed, for *that* customer and company, up to the approved
   amount, until it expires (default 7 days, per company). Decisions are only possible while the order is still a
   quotation; cancelling or confirming the order another way cancels open requests and unused approvals.
5. **Deliver:** once used, the approval also lets that order's pick, pack, delivery and backorder transfers through
   OCA's stock block, while the order stays within the approved amount (see the ceiling rule). Returns, receipts and
   other customers' or orders' transfers are not covered.
6. **Renew:** if a confirmed order grows beyond its approved amount, its transfers are held, even if the customer is
   back under its credit limit. *Request Credit Renewal* on the order sends a new request; once approved, the next
   stock step uses it.
7. **Audit:** every request, decision, Financial Risk Manager override and cancellation is kept with the customer's
   credit position at request time. An override record names the manager who actually confirmed the order and the
   risk message computed by the server. Orders with credit history cannot be deleted (cancel them instead).

### Ceiling rule

The approved amount is an order-specific hard ceiling. After confirmation, the order total is measured at the rate
recorded when the approval was used. Added lines and higher quantities count; later rate movements do not change
the exposure of an unchanged order.

While the order is above its approved amount, manual reservation and validation of its pick, pack and delivery
transfers are refused with a message naming the order. This applies whether or not the customer is over its OCA
credit limit: a customer paying down other balances does not expand an order's approval. No role, `bypass_risk`
context or manager *Continue* lifts the ceiling; only an approved, unexpired renewal does, and it becomes the new
ceiling without changing the old approval. The same check runs in `stock.move._action_done`. Reducing the order
back under the ceiling releases it. Automatic reservation by the scheduler is not blocked (reserving ships nothing).

### Security

OCA skips its checks when the context key `bypass_risk` is set, and Odoo lets RPC clients choose the context. This
addon only honours `bypass_risk` for Financial Risk Managers, or for the specific orders that server code (an
approval, or an online payment) grants in a Python `ContextVar` that no client can set. A forged `bypass_risk` is
reset before OCA's checks on sale confirmation and on transfer confirmation, reservation and validation, including
`stock.move._action_done`. OCA's *Continue* button is checked on the server (managers only) and limited to OCA's
own operations.

### Currency rule

The approved amount is stored in the customer's credit (risk) currency, converted on the request date. At
confirmation the order total is re-converted with the confirmation-date rate. If it exceeds the approved amount, a
new approval is needed. Odoo 20 uses the latest rate dated **strictly before** a date, so a rate entered today
applies from tomorrow.

## Install

| Module | Source |
|---|---|
| `sale_stock`, `mail` | Odoo 20.0 Community |
| `account_financial_risk`, `sale_financial_risk`, `stock_financial_risk` | [OCA credit-control](https://github.com/OCA/credit-control/tree/20.0), branch 20.0 (tested at `132de81`) |

1. Add OCA credit-control 20.0, and the folder that contains this addon, to the server's `addons_path`.
2. Install *Sale Credit Hold Approval*. This installs the three OCA modules.
3. Install Odoo's **Sales** app (`sale_management`) if it isn't installed yet. This addon depends only on
   `sale_stock`; without the Sales app, Odoo hides the Sales menu, and with it the *Sales > Orders > Credit
   Approvals* menu.

## Configure

1. *Invoicing > Customers > (customer) > Financial Risk*: set the credit limit and tick the exposure to include,
   for example *Include Sales Orders* and *Include Unpaid Invoices/Principal Balance* (OCA). The tab is shown only
   to users in OCA's *Financial Risk / User* group.
2. *Settings > Invoicing > Financial Risk*: set **Credit approval responsible** (a Financial Risk Manager) and
   **Credit approval validity** (days). Leave *Allow sale order confirm over the risk* off.
3. Give credit controllers the *Financial Risk / Manager* group.

## Roles

| Role | Group | Can |
|---|---|---|
| Salesperson | Sales / User: Own Documents | Request (and renew); see requests on own orders |
| Sales all documents | Sales / User: All Documents | Request; see all requests |
| Credit controller | Financial Risk / Manager | Approve, reject, override with *Continue* (audited), see all |
| Finance read-only | Financial Risk / User | See all |

Menus: *Sales > Orders > Credit Approvals* and *Invoicing > Customers > Credit Approvals* (list, form, pivot).
Orders show credit banners (pending, usable approval, unusable approval, over the approved amount, rejected), a
*Credit Approvals* smart button, a *Request Credit Renewal* button when needed and a *Credit Hold* search filter.

## Demo

The demo data (loaded only with demo data) contains three fictional customers, one per path:

| Customer | Credit limit | Existing exposure | Quotation | What happens |
|---|---|---|---|---|
| Northwind Supplies | 50,000 | open invoice 3,200 | 4,000 | confirms normally |
| Harbor Retail | 20,000 | open invoice 18,000 | 5,000 | held, approved, shipped; adding a line holds it again |
| Delta Trading | 10,000 | invoice 2,400, 45 days overdue | 1,500 | held, rejected |

Users: *Sam Sales* (`sam`), *Casey Credit* (`casey`, the credit controller) and *Wes Warehouse* (`wes`). Each
demo password equals the login. Build a demo database with:

```sh
odoo-bin -d credit_demo -i bhinder_sale_credit_approval,sale_management --with-demo --stop-after-init
```

The invoices are dated relative to the install day, so Delta's invoice is always overdue.

## Screenshots

Taken on a fresh demo database (times in UTC).

**1. The salesperson's order is over the limit:** OCA's popup now offers *Request Credit Approval*, with a reason.

![The OCA risk popup with Request Credit Approval](static/description/01-request.png)

**2. The credit controller gets a to-do** for the pending request.

![The credit controller's to-do on the pending request](static/description/02-todo.png)

**3. The approval form** shows the customer's credit position at the time of the request.

![The approval form](static/description/03-approval.png)

**4. The approved order confirms;** the chatter records who approved it, for how much and until when.

![The confirmed order and its chatter](static/description/04-confirmed.png)

**5. The approved order ships** although the customer is over its credit limit.

![The delivery, validated](static/description/05-delivery.png)

**6. The order grows after approval:** its next delivery is refused until a renewal is approved.

![The delivery refused over the approved amount](static/description/06-ceiling.png)

**7. Every decision on record:** approvals by state and customer.

![The approvals pivot](static/description/07-pivot.png)

## Tests and checks

86 automated tests (`TransactionCase`, `post_install`), run on Odoo 20.0 Community:

| File | Tests | Covers |
|---|---|---|
| `test_credit_approval.py` | 21 | The workflow: request, reason, one pending request, decide, no self-approval, confirm, expiry, a larger order needs a new approval, who sees what; the credit snapshot, the exceeded limit named in the risk message, the validity shown in the requester's time zone |
| `test_credit_approval_security.py` | 17 | Forged `bypass_risk` over RPC, the server-side *Continue* check, override audit, approvals bound to customer, invoice address and company, multi-company access, immutable snapshots |
| `test_credit_approval_ceiling.py` | 16 | Order changes after confirmation, backorders, rate moves, mixed and batch transfers, returns, renewals, two- and three-step deliveries |
| `test_credit_approval_lifecycle.py` | 12 | Cancel and reset, stale requests, repeated decisions, the exact approved amount and one cent above it, deleting orders with history |
| `test_credit_approval_hard_ceiling.py` | 9 | The ceiling holds after the customer pays down other balances; renewals and expiry; transfers injected into a validation |
| `test_credit_approval_currency.py` | 7 | Foreign-currency orders, rate changes after approval, today's rate not used today, manual credit currency |
| `test_credit_approval_stock.py` | 4 | Approved orders and their backorders deliver; other deliveries stay blocked |

Results, 2026-12-21 and 2026-12-22:

- All 86 pass on a database without demo data (`0 failed, 0 error(s)`); the 83 that predate the 2026-12-22
  message fixes also passed on the demo database. The tests create their own currency rates and do not depend
  on demo data.
- Regression, 2026-12-21, with 83 addon tests: with OCA risk, core `sale` and `sale_stock` and this addon together
  (582 tests), the only 2 errors are two core `sale` tests that fail the same way on a database without this addon.
- Removing a safeguard makes the related tests fail, checked by temporarily disabling each one. On 2026-12-19, with
  73 addon tests: without the per-order bypass grant, 7 security tests fail; without the order and company binding,
  3 fail. On 2026-12-21: without the ceiling check, 8 of the 9 hard-ceiling tests fail.
- The demo walkthrough passes step by step in a real browser (driven by a script in headless Chromium,
  2026-12-22), and uninstalling the addon leaves OCA Financial Risk working as before.
- Lint: ruff and pylint-odoo (`--valid-odoo-versions=18.0,20.0`) clean, 10.00/10.

Run the tests on a new database:

```sh
odoo-bin -d <new_test_db> -i bhinder_sale_credit_approval --without-demo=True \
  --test-tags /bhinder_sale_credit_approval --stop-after-init
```

## Limitations

- Only Odoo 20.0 Community has been tested. It has not been used on a production database.
- OCA's invoice posting check (`account_financial_risk`) also trusts `bypass_risk`; this addon does not change
  invoice posting.
- Returns and receipts are not covered by an approval; automatic reservation by the scheduler is not blocked.
- No email templates, SMS or mobile approval: notifications use activities and the chatter.
