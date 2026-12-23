from datetime import timedelta

from freezegun import freeze_time

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import format_datetime

from .common import WIZARD_MODEL, CreditApprovalCommon


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApproval(CreditApprovalCommon):
    def test_01_within_limit_confirms(self):
        order = self._create_order(500.0)
        self.assertIs(self._confirm(order), True)
        self.assertEqual(order.state, "sale")
        self.assertFalse(order.sudo().credit_approval_ids)
        self.assertEqual(order.credit_approval_state, "none")

    def test_02_over_limit_blocks(self):
        order = self._create_order(1500.0)
        self.assertBlocked(self._confirm(order), order)

    def test_03_reason_required(self):
        order = self._create_order(1500.0)
        result = self._confirm(order)
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.salesman).browse(result["res_id"])
        )
        self.assertFalse(wizard.is_credit_renewal)
        wizard.credit_approval_reason = "   "
        with self.assertRaises(UserError):
            wizard.action_request_credit_approval()
        self.assertFalse(order.sudo().credit_approval_ids)

    def test_04_request_creates_pending_with_snapshot_and_activity(self):
        order = self._create_order(1500.0)
        approval = self._request(order)
        self.assertEqual(approval.state, "pending")
        self.assertTrue(approval.name.startswith("CRA/"))
        self.assertEqual(approval.requested_by_id, self.salesman)
        self.assertEqual(approval.partner_id, self.partner)
        self.assertEqual(approval.currency_id, self.main_currency)
        self.assertAlmostEqual(approval.amount_requested, 1500.0)
        self.assertAlmostEqual(approval.credit_limit_snapshot, 1000.0)
        self.assertTrue(approval.exception_msg)
        self.assertEqual(approval.activity_ids.user_id, self.controller)
        self.assertEqual(order.credit_approval_state, "pending")
        self.assertIn(order.state, ("draft", "sent"))
        messages = self.env["mail.message"].search(
            [("model", "=", "sale.order"), ("res_id", "=", order.id)],
        )
        self.assertTrue(any(approval.name in (m.body or "") for m in messages))

    def test_05_one_pending_request_per_order(self):
        order = self._create_order(1500.0)
        self._request(order)
        with self.assertRaises(UserError):
            self.env["sale.credit.approval"].with_user(self.salesman).create(
                {"order_id": order.id, "reason": "Again"},
            )

    def test_06_salesman_cannot_decide_or_tamper(self):
        approval = self._request(self._create_order(1500.0))
        with self.assertRaises(AccessError):
            approval.with_user(self.salesman).action_approve()
        with self.assertRaises(AccessError):
            approval.with_user(self.salesman).action_reject()
        with self.assertRaises((AccessError, UserError)):
            approval.with_user(self.salesman).write({"state": "approved"})
        with self.assertRaises(UserError):
            approval.with_user(self.controller).write({"amount_requested": 99999.0})
        self.assertEqual(approval.state, "pending")

    def test_07_no_self_approval(self):
        order = self._create_order(1500.0, user=self.controller2)
        approval = self._request(order, user=self.controller2)
        with self.assertRaises(UserError):
            approval.with_user(self.controller2).action_approve()
        self._approve(approval, self.controller)
        self.assertEqual(approval.state, "approved")

    def test_08_approve_then_confirm(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        self.assertEqual(approval.state, "approved")
        self.assertEqual(approval.decided_by_id, self.controller)
        self.assertEqual(approval.valid_until, approval.decided_on + timedelta(days=7))
        self.assertFalse(approval.activity_ids, "The controller's to-do is closed")
        self.assertIs(self._confirm(order), True)
        self.assertEqual(order.state, "sale")
        self.assertEqual(approval.state, "used")
        self.assertTrue(approval.used_on)
        self.assertEqual(order.credit_approval_state, "used")

    def test_09_amount_increase_requires_new_approval(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        # Set the price explicitly: changing only the quantity re-applies the pricelist price.
        order.order_line.with_user(self.salesman).price_unit = 3000.0
        self.assertAlmostEqual(order.amount_total, 3000.0)
        self.assertBlocked(self._confirm(order), order)
        self.assertEqual(
            approval.state,
            "approved",
            "Never consumed or extended silently",
        )

    def test_10_expired_approval_blocks(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        with freeze_time(fields.Datetime.now() + timedelta(days=8)):
            self.assertTrue(approval.is_expired)
            self.assertIn(
                approval,
                self.env["sale.credit.approval"].search([("is_expired", "=", True)]),
            )
            self.assertBlocked(self._confirm(order), order)
        self.assertEqual(approval.state, "approved")

    def test_11_reject_requires_note_and_notifies(self):
        order = self._create_order(1500.0)
        approval = self._request(order)
        with self.assertRaises(UserError):
            approval.with_user(self.controller).action_reject()
        approval.with_user(
            self.controller,
        ).decision_note = "Two invoices overdue > 60 days"
        approval.with_user(self.controller).action_reject()
        self.assertEqual(approval.state, "rejected")
        self.assertEqual(order.credit_approval_state, "rejected")
        self.assertFalse(approval.activity_ids)
        notified = self.env["mail.message"].search(
            [
                ("model", "=", "sale.order"),
                ("res_id", "=", order.id),
                ("partner_ids", "in", self.salesman.partner_id.ids),
            ],
        )
        self.assertTrue(notified, "The requester is notified of the rejection")
        self.assertBlocked(self._confirm(order), order)
        new_request = self._request(order, reason="Customer paid one invoice today")
        self.assertEqual(new_request.state, "pending")

    def test_12_approval_is_scoped_to_its_order(self):
        order_a = self._create_order(1500.0)
        self._approve(self._request(order_a))
        order_b = self._create_order(1500.0)
        self.assertBlocked(self._confirm(order_b), order_b)
        self.assertIs(self._confirm(order_a), True)

    def test_13_salespeople_only_see_their_own_requests(self):
        approval = self._request(self._create_order(1500.0))
        Approval = self.env["sale.credit.approval"]
        self.assertFalse(
            Approval.with_user(self.salesman2).search([("id", "=", approval.id)]),
        )
        self.assertTrue(
            Approval.with_user(self.salesman).search([("id", "=", approval.id)]),
        )
        self.assertTrue(
            Approval.with_user(self.controller).search([("id", "=", approval.id)]),
        )

    def test_14_responsible_must_be_configured(self):
        self.company.credit_approval_responsible_id = False
        with self.assertRaises(UserError):
            self._request(self._create_order(1500.0))
        self.company.credit_approval_responsible_id = self.salesman2
        with self.assertRaises(UserError):
            self._request(self._create_order(1500.0))

    def test_15_manager_direct_override_is_audited(self):
        order = self._create_order(1500.0, user=self.controller)
        result = self._confirm(order, self.controller)
        self.assertBlocked(result, order)
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.controller).browse(result["res_id"])
        )
        wizard.button_continue()
        self.assertEqual(order.state, "sale")
        audit = order.sudo().credit_approval_ids
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit.state, "used")
        self.assertEqual(audit.decided_by_id, self.controller)

    def test_16_client_cannot_forge_decision_fields(self):
        order = self._create_order(1500.0)
        approval = (
            self.env["sale.credit.approval"]
            .with_user(self.salesman)
            .create(
                {
                    "order_id": order.id,
                    "reason": "Forged",
                    "state": "approved",
                    "amount_requested": 99999.0,
                    "valid_until": fields.Datetime.now() + timedelta(days=365),
                },
            )
        )
        self.assertEqual(approval.state, "pending")
        self.assertAlmostEqual(approval.amount_requested, 1500.0)
        self.assertFalse(approval.valid_until)

    def test_17_validity_is_configurable(self):
        self.company.credit_approval_validity_days = 3
        approval = self._approve(self._request(self._create_order(1500.0)))
        self.assertEqual(approval.valid_until, approval.decided_on + timedelta(days=3))

    def test_18_new_request_cancels_unused_approval(self):
        order = self._create_order(1500.0)
        first = self._approve(self._request(order))
        order.order_line.with_user(self.salesman).price_unit = 3000.0
        second = self._request(order, reason="Order doubled")
        self.assertEqual(first.state, "cancelled")
        self.assertEqual(second.state, "pending")
        self.assertAlmostEqual(second.amount_requested, 3000.0)

    # ------------------------------------------------------------------
    # Credit snapshot, risk message and validity display
    # ------------------------------------------------------------------

    def _post_invoice(self, amount, days_due):
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner.id,
                "invoice_date": self.today - timedelta(days=30),
                "invoice_date_due": self.today + timedelta(days=days_due),
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product.id,
                            "quantity": 1.0,
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                        },
                    ),
                ],
            },
        )
        invoice.action_post()
        # The risk amounts are non-stored computes: drop values cached earlier in this
        # transaction (in the UI, posting and confirming are separate requests).
        self.env.invalidate_all()
        return invoice

    def test_19_snapshot_includes_open_invoices(self):
        """The snapshot breaks the total risk down into its open invoices."""
        self.partner.risk_invoice_open_include = True
        self._post_invoice(300.0, days_due=20)
        approval = self._request(self._create_order(800.0))
        self.assertAlmostEqual(approval.risk_invoice_open_snapshot, 300.0)
        self.assertAlmostEqual(approval.risk_total_snapshot, 300.0)
        with self.assertRaises(UserError):
            approval.with_user(self.controller).write(
                {"risk_invoice_open_snapshot": 0.0},
            )

    def test_20_risk_message_names_the_exceeded_limit(self):
        """OCA's bare "Financial risk exceeded." also says which limit and by how much."""
        self.partner.write(
            {"risk_invoice_unpaid_include": True, "risk_invoice_unpaid_limit": 1.0},
        )
        self._post_invoice(200.0, days_due=-10)
        order = self._create_order(100.0)
        result = self._confirm(order)
        self.assertBlocked(result, order)
        currency = self.main_currency
        detail = f"{currency.format(200.0)} (limit {currency.format(1.0)})"
        wizard = self.env[WIZARD_MODEL].browse(result["res_id"])
        self.assertIn("Financial risk exceeded.", wizard.exception_msg)
        self.assertIn(detail, wizard.exception_msg)
        wizard.with_user(self.salesman).credit_approval_reason = "Paying this week"
        wizard.with_user(self.salesman).action_request_credit_approval()
        approval = order.sudo().credit_approval_ids
        self.assertIn(detail, approval.exception_msg)
        self.assertAlmostEqual(approval.risk_invoice_unpaid_snapshot, 200.0)

    def test_21_approval_message_shows_validity_in_requester_zone(self):
        """The chatter shows the validity in the requester's time zone, named."""
        self.salesman.tz = "Asia/Karachi"
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        local = format_datetime(
            self.env,
            approval.valid_until,
            tz="Asia/Karachi",
            dt_format="short",
        )
        bodies = " ".join(
            self.env["mail.message"]
            .search([("model", "=", "sale.order"), ("res_id", "=", order.id)])
            .mapped("body"),
        )
        self.assertIn(f"valid until {local} (Asia/Karachi)", bodies)
        self.assertNotIn(fields.Datetime.to_string(approval.valid_until), bodies)
