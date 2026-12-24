# Demo case study: credit hold and approval for sales orders (Odoo 20 Community)

> An independently developed demonstration inspired by public Odoo community discussions.
> It is not a client project and uses no client data.

| | |
|---|---|
| **Type** | Demo. Not client work |
| **Odoo** | 20.0 Community only. No other version or edition is claimed |
| **Builds on** | OCA `credit-control` 20.0 (`account_financial_risk`, `sale_financial_risk`, `stock_financial_risk`) |
| **Licence** | AGPL-3 |
| **Code** | [`bhinder_sale_credit_approval`](../../bhinder_sale_credit_approval/) (branch `20.0`) |
| **Author** | Muhammad Saad Bhinder, Bhinder Odoo Solutions |

## The problem

Companies that sell to other businesses on credit terms often want a simple rule: if a customer is over its credit
limit, the order waits until someone in credit control says yes. The same request comes up again and again on the
Odoo forum:

- [How to automatically block sales for contacts that have exceeded their credit limit and require approval from another user.](https://www.odoo.com/forum/help-1/how-to-automatically-block-sales-for-contacts-that-have-exceeded-their-credit-limit-and-require-approval-from-another-user-271000)
- [Placing Sales orders on hold for exceeding credit limit](https://www.odoo.com/forum/help-1/placing-sales-orders-on-hold-for-exceeding-credit-limit-287041)
- [Credit limit with blocking feature using Studio](https://www.odoo.com/forum/help-1/credit-limit-with-blocking-feature-using-studio-210447)

Odoo 20 Community shows a warning on the quotation, but the salesperson can still confirm it, and the warehouse can
still ship it. The answers in those threads use Studio approval rules or the Approvals app, which are Enterprise
features, a custom override of order confirmation, or point to the OCA's credit-control modules.

The OCA modules do add a real block. But a blocked salesperson then hits a dead end: a popup whose only way
forward is a *Continue* button that only a manager can press. There is no request, no notification to credit
control, and no record of who approved what, or why.

## My approach: standard first, then a thin custom layer

I started by checking what standard Odoo and the OCA modules already do, so that the custom code would only fill
the gap.

| Need | Covered by |
|---|---|
| A credit limit per customer, with exposure including open orders and overdue invoices | OCA, configuration only |
| Block order confirmation over the limit | OCA, configuration only |
| Block deliveries for customers at risk | OCA, configuration only |
| Ask for an approval from the block, with a reason | My addon |
| A hold state on the order that anyone can see and filter on | My addon |
| A to-do for credit control, and a notification back to the salesperson | My addon, using Odoo's standard activities and chatter |
| An approval for one order, limited in amount and time | My addon |
| An approved order can ship although the customer is over its limit | My addon |
| An audit trail and a report of every decision | My addon |

The credit limit, the confirmation block and the delivery block are standard OCA configuration. The addon,
`bhinder_sale_credit_approval`, adds the rest. It does not
change any OCA code.

## How it works

1. **Request.** The OCA popup gets a *Request Credit Approval* button with a mandatory reason. The quotation goes
   on credit hold.
2. **Notify.** The person responsible for credit approvals gets a to-do.
3. **Decide.** A credit controller approves, or rejects with a note. Nobody can decide on their own request. The
   salesperson sees the decision in the order's chatter.
4. **Confirm.** The approval lets that one order be confirmed, for that customer, up to the approved amount, until
   it expires (7 days by default).
5. **Deliver.** The approval also lets that order's own deliveries through OCA's stock block.
6. **Renew.** If the order grows after approval, its deliveries are held again until a renewal is approved.
7. **Audit.** Every request, decision and override is kept, with the customer's credit position at the time of
   the request.

![The OCA popup with Request Credit Approval](../../bhinder_sale_credit_approval/static/description/01-request.png)

![The approval form with the customer's credit position](../../bhinder_sale_credit_approval/static/description/03-approval.png)

![A delivery refused after the order grew beyond its approval](../../bhinder_sale_credit_approval/static/description/06-ceiling.png)

## Two design decisions

**An approval is a ceiling for one order.** An approval is for a specific order and amount, not a general
permission for the customer. If someone adds lines after approval, the order's deliveries stop until a renewal is
approved. That holds even if the customer has meanwhile paid other invoices and is back under its limit: paying
down other balances does not widen an approval. Foreign-currency orders are measured at the rate recorded when the
approval was used, so a later rate change does not move an unchanged order over its ceiling.

**The block can't be bypassed from outside.** The OCA modules skip their checks when a technical flag
(`bypass_risk`) is set in the request context, and Odoo lets API clients choose that context. Anyone with API access
could therefore skip the credit check. In this addon, only credit managers, or the specific orders that the server
itself has approved, can pass the check. The server keeps that permission in memory, for those orders only, where
no API call can set it. The manager-only
*Continue* button is also checked on the server, not just hidden in the screen.

## How I tested it

- **86 automated tests** for the addon, covering the workflow, security, the per-order ceiling, currencies,
  deliveries and the order lifecycle. All pass on a fresh Odoo 20.0 Community database.
- **Regression** (2026-12-21, with 83 addon tests): with the OCA modules and Odoo's own `sale` and `sale_stock`
  tests, 582 tests in total, the only 2 errors are core tests that fail in exactly the same way without my addon.
- **Do the tests catch real mistakes?** I switched off each safeguard in turn and checked that the tests caught
  it. Without the bypass protection, 7 security tests fail (2026-12-19, with 73 addon tests); without the
  ceiling, 8 of its 9 tests fail (2026-12-21).
- **In the browser:** a 16-step walkthrough with three fictional customers (one within its limit, one approved,
  one rejected), driven step by step in a real browser (automated, headless Chromium), logged in as a salesperson,
  a credit controller and a warehouse user.
- **Uninstall:** removing the addon leaves the OCA credit checks working as before.
- **Lint:** ruff and pylint-odoo, both clean.

## Limitations

- Tested on Odoo 20.0 Community only. It has not been used on a production database.
- OCA's own check when posting invoices also trusts the `bypass_risk` flag. This addon doesn't change invoice
  posting.
- Returns and receipts are not covered by an approval.
- Notifications use Odoo's activities and chatter. There are no emails or mobile approvals.

## About this demo

I built this to show how I work on Odoo: start from what standard Odoo and the OCA already do, add only the missing
part, and test it as if it were going into production. It is a demonstration, not a client project, and no
results or savings are claimed.
