from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import CreditApprovalCommon


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalLifecycle(CreditApprovalCommon):
    """Stale requests, and further lifecycle regression coverage."""

    def _cancel(self, order):
        order.with_user(self.salesman).action_cancel()
        self.assertEqual(order.state, "cancel")

    # ------------------------------------------------------------------
    # Stale requests: cancellation and confirmation without approval
    # ------------------------------------------------------------------

    def test_01_cancel_closes_pending_request_and_activity(self):
        order = self._create_order(1500.0)
        approval = self._request(order)
        self.assertTrue(approval.activity_ids)
        self._cancel(order)
        self.assertEqual(approval.state, "cancelled")
        self.assertFalse(approval.activity_ids)
        with self.assertRaises(UserError):
            approval.with_user(self.controller).action_approve()

    def test_02_unused_approval_dies_with_cancel_and_reset(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        self._cancel(order)
        self.assertEqual(approval.state, "cancelled")
        order.with_user(self.salesman).action_draft()
        self.assertBlocked(self._confirm(order), order)

    def test_03_used_approval_does_not_survive_cancel_and_reset(self):
        order, approval = self._approved_confirmed(1500.0)
        self._cancel(order)
        self.assertFalse(order.sudo().credit_approval_id)
        self.assertEqual(approval.state, "used", "History is kept")
        order.with_user(self.salesman).action_draft()
        self.assertBlocked(self._confirm(order), order)

    def test_04_confirmation_without_approval_closes_open_requests(self):
        order = self._create_order(1500.0)
        approval = self._request(order)
        # The customer's limit is raised: the order now confirms without the approval.
        self.partner.with_company(self.company).credit_limit = 5000.0
        self.assertIs(self._confirm(order), True)
        self.assertEqual(approval.state, "cancelled")
        self.assertFalse(approval.activity_ids)
        self.assertFalse(order.sudo().credit_approval_id)

    def test_05_no_decision_once_the_order_left_quotation(self):
        order = self._create_order(1500.0)
        approval = self._request(order)
        # Another module moves the order on without going through action_confirm.
        order.sudo().write({"state": "sale"})
        with self.assertRaises(UserError):
            approval.with_user(self.controller).action_approve()
        approval.with_user(self.controller).decision_note = "Too late"
        with self.assertRaises(UserError):
            approval.with_user(self.controller).action_reject()
        self.assertEqual(approval.state, "pending")

    # ------------------------------------------------------------------
    # Repeated and invalid decisions
    # ------------------------------------------------------------------

    def test_06_repeated_decisions_are_refused(self):
        approval = self._approve(self._request(self._create_order(1500.0)))
        with self.assertRaises(UserError):
            approval.with_user(self.controller).action_approve()
        with self.assertRaises(UserError):
            approval.with_user(self.controller2).action_reject()
        rejected = self._request(self._create_order(1500.0))
        rejected.with_user(self.controller).decision_note = "No"
        rejected.with_user(self.controller).action_reject()
        for action in ("action_reject", "action_approve"):
            with self.assertRaises(UserError):
                getattr(rejected.with_user(self.controller2), action)()
        self.assertEqual(rejected.state, "rejected")

    def test_07_cancelled_request_cannot_be_acted_on(self):
        order = self._create_order(1500.0)
        first = self._approve(self._request(order))
        order.order_line.with_user(self.salesman).price_unit = 1600.0
        self._request(order, reason="Replaces the first")
        self.assertEqual(first.state, "cancelled")
        with self.assertRaises(UserError):
            first.with_user(self.controller2).action_approve()
        with self.assertRaises(UserError):
            first.with_user(self.controller2).decision_note = "Edit"
        self.assertBlocked(self._confirm(order), order)

    # ------------------------------------------------------------------
    # Boundaries
    # ------------------------------------------------------------------

    def test_08_exact_approved_amount_is_allowed(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        self.assertIs(self._confirm(order), True)
        self.assertEqual(approval.state, "used")

    def test_09_one_cent_above_the_approved_amount_is_refused(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        order.order_line.with_user(self.salesman).price_unit = 1500.01
        self.assertBlocked(self._confirm(order), order)
        self.assertEqual(approval.state, "approved")

    def test_10_currency_rounding(self):
        # 3000.01 foreign / 2 = 1500.005: the request rounds it, the same order still fits.
        order = self._create_order(3000.01, currency=self.foreign_currency)
        approval = self._approve(self._request(order))
        self.assertIn(round(approval.amount_requested, 2), (1500.0, 1500.01))
        self.assertIs(self._confirm(order), True)
        # One cent above in the credit currency (3000.04 / 2 = 1500.02) does not fit.
        order2 = self._create_order(3000.01, currency=self.foreign_currency)
        approval2 = self._approve(self._request(order2))
        order2.order_line.with_user(self.salesman).price_unit = 3000.04
        self.assertBlocked(self._confirm(order2), order2)
        self.assertEqual(approval2.state, "approved")

    def test_11_validity_days_below_one_are_refused(self):
        for days in (0, -1):
            with self.assertRaises(ValidationError):
                self.company.credit_approval_validity_days = days
                self.company.flush_recordset()
        self.assertEqual(self.company.credit_approval_validity_days, 7)

    def test_12_order_with_history_cannot_be_deleted(self):
        order = self._create_order(1500.0)
        self._request(order)
        self._cancel(order)
        sales_admin = new_test_user(
            self.env,
            login="cra_sales_admin",
            groups="base.group_user,sales_team.group_sale_manager",
        )
        with self.assertRaises(UserError) as error:
            order.with_user(sales_admin).unlink()
        self.assertIn("credit approval history", str(error.exception))
        self.assertTrue(order.exists())
