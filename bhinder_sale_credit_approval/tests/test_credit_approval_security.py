from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import RISK_MANAGER, WIZARD_MODEL, CreditApprovalCommon
from odoo.addons.bhinder_sale_credit_approval.models.credit_bypass import (
    ANY_ORDER,
    credit_bypass_grant,
    is_granted,
)


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalSecurity(CreditApprovalCommon):
    """Forged bypass, approval binding, server-only fields and decision notes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Confirmed while the customer was within its limit.
        cls.small_order = CreditApprovalCommon._create_order(cls, 600.0)
        cls.small_order.with_user(cls.salesman).action_confirm()

    def _customer_over_risk(self):
        """Approve and confirm a big order: the customer is now over its credit limit."""
        order, _approval = self._approved_confirmed(1500.0)
        self.assertTrue(self.partner.with_company(self.company).risk_exception)
        return order

    # ------------------------------------------------------------------
    # Client-supplied bypass_risk
    # ------------------------------------------------------------------

    def test_01_rpc_bypass_cannot_confirm_for_salesperson(self):
        order = self._create_order(1500.0)
        result = self._rpc(
            self.salesman,
            order,
            "action_confirm",
            {"bypass_risk": True},
        )
        self.assertBlocked(result, order)
        self.assertFalse(order.sudo().credit_approval_ids)

    def test_02_rpc_bypass_cannot_validate_or_reserve_a_held_delivery(self):
        self._customer_over_risk()
        picking = self._open_pickings(self.small_order)
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        context = {"bypass_risk": True}
        self.assertRiskWizard(
            self._rpc(self.stock_user, picking, "button_validate", context),
        )
        self.assertRiskWizard(
            self._rpc(self.stock_user, picking, "action_assign", context),
        )
        self.assertNotEqual(picking.state, "done")

    def test_03_transfer_injected_into_approved_validation_is_refused(self):
        big = self._customer_over_risk()
        covered = self._open_pickings(big)
        held = self._open_pickings(self.small_order)
        for move in (covered | held).move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        # Odoo's button_validate also processes transfers listed in this context key.
        context = {"bypass_risk": True, "picking_ids_not_to_backorder": held.ids}
        with self.assertRaises(UserError):
            self._rpc(self.stock_user, covered, "button_validate", context)
        self.assertNotEqual(held.state, "done")
        # The approved delivery on its own still goes through.
        self._validate(covered)
        self.assertEqual(covered.state, "done")
        self.assertNotEqual(held.state, "done")

    def test_04_button_continue_requires_a_manager(self):
        order = self._create_order(1500.0)
        result = self._confirm(order)
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.salesman).browse(result["res_id"])
        )
        with self.assertRaises(AccessError):
            wizard.button_continue()
        with self.assertRaises(AccessError):
            self._rpc(self.salesman, wizard, "button_continue", {})
        self.assertEqual(order.state, "draft")
        # Same for a held delivery.
        self._customer_over_risk()
        picking = self._open_pickings(self.small_order)
        result = self._validate(picking)
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.stock_user).browse(result["res_id"])
        )
        with self.assertRaises(AccessError):
            wizard.button_continue()
        self.assertNotEqual(picking.state, "done")

    def test_05_continue_method_allowlist(self):
        order = self._create_order(1500.0, user=self.controller)
        Wizard = self.env[WIZARD_MODEL].with_user(self.controller)
        for origin, method in (
            (order, "action_cancel"),
            (order, "unlink"),
            (self.other_partner, "unlink"),
            (order, False),
        ):
            wizard = Wizard.create(
                {
                    "partner_id": self.partner.id,
                    "origin_reference": f"{origin._name},{origin.id}",
                    "continue_method": method,
                },
            )
            with self.assertRaises(UserError):
                wizard.button_continue()
        self.assertEqual(order.state, "draft")
        self.assertTrue(self.other_partner.exists())

    def test_06_manager_override_audit_uses_server_data(self):
        order = self._create_order(1500.0, user=self.controller)
        result = self._confirm(order, self.controller)
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.controller).browse(result["res_id"])
        )
        wizard.exception_msg = "Forged: nothing to see here"
        wizard.button_continue()
        self.assertEqual(order.state, "sale")
        audit = order.sudo().credit_approval_ids
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit.state, "used")
        self.assertEqual(audit.requested_by_id, self.controller)
        self.assertEqual(audit.decided_by_id, self.controller)
        self.assertNotIn("Forged", audit.exception_msg)
        self.assertIn("financial risk", audit.exception_msg)
        self.assertIn(self.controller.name, audit.decision_note)
        self.assertAlmostEqual(audit.amount_requested, 1500.0)
        self.assertEqual(order.sudo().credit_approval_id, audit)

    def test_07_manager_rpc_bypass_is_honoured_and_audited(self):
        order = self._create_order(1500.0, user=self.controller)
        result = self._rpc(
            self.controller,
            order,
            "action_confirm",
            {"bypass_risk": True},
        )
        self.assertIs(result, True)
        self.assertEqual(order.state, "sale")
        audit = order.sudo().credit_approval_ids
        self.assertEqual(audit.state, "used")
        self.assertEqual(audit.decided_by_id, self.controller)

    def test_08_manager_can_still_continue_a_held_delivery(self):
        self._customer_over_risk()
        picking = self._open_pickings(self.small_order)
        result = self._validate(picking, user=self.controller)
        self.assertRiskWizard(result)
        self.env[WIZARD_MODEL].with_user(self.controller).browse(
            result["res_id"],
        ).button_continue()
        self.assertEqual(picking.state, "done")

    def test_09_internal_operations_still_work(self):
        # A forged bypass does not stop a legitimate approval from being used...
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        result = self._rpc(
            self.salesman,
            order,
            "action_confirm",
            {"bypass_risk": True},
        )
        self.assertIs(result, True)
        self.assertEqual(approval.state, "used")
        # ...nor its delivery, validated by a stock user with the internal grant.
        picking = self._open_pickings(order)
        self.assertIs(self._validate(picking), True)
        self.assertEqual(picking.state, "done")

    def test_10_grant_is_scoped_to_orders_and_reset(self):
        self.assertFalse(is_granted({1}))
        self.assertTrue(is_granted(set()))
        with credit_bypass_grant([1, 2]):
            self.assertTrue(is_granted({1}))
            self.assertTrue(is_granted({1, 2}))
            self.assertFalse(is_granted({3}))
            self.assertFalse(is_granted({1, None}))
            with credit_bypass_grant([3]):
                self.assertTrue(is_granted({1, 3}))
            self.assertFalse(is_granted({3}))
        self.assertFalse(is_granted({1}))
        with credit_bypass_grant(ANY_ORDER):
            self.assertTrue(is_granted({None, 42}))
        with self.assertRaises(ZeroDivisionError), credit_bypass_grant([7]):
            raise ZeroDivisionError
        self.assertFalse(is_granted({7}))

    def test_11_order_credit_links_are_server_only(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        other = self._create_order(1500.0)
        for vals in (
            {"credit_approval_id": approval.id},
            {"credit_approval_ids": [Command.link(approval.id)]},
            {"credit_approval_state": "approved"},
        ):
            with self.assertRaises(UserError):
                other.with_user(self.salesman).write(vals)
        self.assertBlocked(self._confirm(other), other)

    # ------------------------------------------------------------------
    # Approvals are bound to customer and company
    # ------------------------------------------------------------------

    def test_12_approval_not_reused_after_customer_change(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        # Same currency, within the approved amount, but another customer (also over limit).
        order.with_user(self.salesman).partner_id = self.other_partner
        self.assertFalse(order._get_valid_credit_approval()[0])
        self.assertBlocked(self._confirm(order), order)
        self.assertEqual(approval.state, "approved")

    def test_13_approval_not_reused_after_invoice_address_change(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        order.with_user(self.salesman).partner_invoice_id = self.other_partner
        self.assertBlocked(self._confirm(order), order)
        self.assertEqual(approval.state, "approved")

    def test_14_approval_not_reused_in_another_company(self):
        company_b = self.env["res.company"].create({"name": "CRA Company B"})
        warehouse_b = self.env["stock.warehouse"].search(
            [("company_id", "=", company_b.id)],
            limit=1,
        )
        self.partner.with_company(company_b).write(
            {"credit_limit": 1000.0, "risk_sale_order_include": True},
        )
        self.controller.write({"company_ids": [Command.link(company_b.id)]})
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        order.sudo().write(
            {
                "company_id": company_b.id,
                "warehouse_id": warehouse_b.id,
                "team_id": False,
            },
        )
        self.assertEqual(approval.company_id, self.company)
        self.assertFalse(order._get_valid_credit_approval()[0])
        result = (
            order.with_user(self.controller)
            .with_context(
                allowed_company_ids=[company_b.id, self.company.id],
            )
            .action_confirm()
        )
        self.assertBlocked(result, order)
        self.assertEqual(approval.state, "approved")

    def test_15_cross_company_reads_and_writes_are_refused(self):
        company_b = self.env["res.company"].create({"name": "CRA Company B2"})
        controller_b = new_test_user(
            self.env,
            login="cra_credit_b",
            groups=f"base.group_user,sales_team.group_sale_salesman_all_leads,{RISK_MANAGER}",
            company_id=company_b.id,
            company_ids=[Command.set([company_b.id])],
        )
        approval = self._request(self._create_order(1500.0))
        Approval = self.env["sale.credit.approval"].with_user(controller_b)
        self.assertNotIn(approval, Approval.search([]))
        with self.assertRaises(AccessError):
            approval.with_user(controller_b).read(["name"])
        with self.assertRaises(AccessError):
            approval.with_user(controller_b).write({"decision_note": "From B"})
        with self.assertRaises(AccessError):
            approval.with_user(controller_b).action_approve()
        self.assertEqual(approval.state, "pending")

    # ------------------------------------------------------------------
    # Server-only fields and decision notes
    # ------------------------------------------------------------------

    def test_16_salesperson_cannot_prefill_decision_note(self):
        order = self._create_order(1500.0)
        approval = (
            self.env["sale.credit.approval"]
            .with_user(self.salesman)
            .create(
                {
                    "order_id": order.id,
                    "reason": "Please",
                    "decision_note": "Approved by Credit Control",
                },
            )
        )
        self.assertFalse(approval.decision_note)
        with self.assertRaises(AccessError):
            approval.with_user(self.salesman).decision_note = "Approved"
        self.assertFalse(approval.decision_note)

    def test_17_snapshot_fields_are_immutable(self):
        approval = self._request(self._create_order(1500.0))
        company_b = self.env["res.company"].create({"name": "CRA Company B3"})
        for vals in (
            {"company_id": company_b.id},
            {"user_id": self.salesman2.id},
            {"partner_id": self.other_partner.id},
            {"is_renewal": True},
            {"credit_rate": 9.0},
        ):
            with self.assertRaises(UserError):
                approval.with_user(self.controller).write(vals)
        self.assertEqual(approval.company_id, self.company)
        self.assertEqual(approval.user_id, self.salesman)
