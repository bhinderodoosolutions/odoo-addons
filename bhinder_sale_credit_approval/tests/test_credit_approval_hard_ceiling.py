from datetime import timedelta

from freezegun import freeze_time

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import CEILING_MESSAGE, WIZARD_MODEL, CreditApprovalCommon


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalHardCeiling(CreditApprovalCommon):
    """The approved amount is an order-specific hard ceiling.

    It holds whether or not the customer is over its OCA credit limit. A customer paying
    down other balances never expands an order's approved amount.

    Fixture: credit limit 3000. An older order of 1500 is confirmed within the limit. The big
    order (2000) needs approval because 1500 + 2000 > 3000. Paying the older order's invoice
    brings the customer back under the limit.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner.with_company(cls.company).credit_limit = 3000.0
        cls.invoiced_product = cls.env["product.product"].create(
            {
                "name": "CRA Invoiced On Order",
                "type": "consu",
                "invoice_policy": "order",
                "list_price": 100.0,
                "taxes_id": [Command.clear()],
            },
        )
        cls.older = CreditApprovalCommon._create_order(
            cls,
            1500.0,
            product=cls.invoiced_product,
        )
        cls.older.with_user(cls.salesman).action_confirm()
        cls.controller.write(
            {"group_ids": [Command.link(cls.env.ref("stock.group_stock_user").id)]},
        )

    def _risk_exception(self):
        self.env.invalidate_all()
        return self.partner.with_company(self.company).risk_exception

    def _pay_down(self):
        """The customer pays the older order in full: invoice it and register the payment."""
        invoice = self.older._create_invoices()
        invoice.action_post()
        self.env["account.payment.register"].with_context(
            active_model="account.move",
            active_ids=invoice.ids,
        ).create({})._create_payments()
        self.assertIn(invoice.payment_state, ("paid", "in_payment"))
        self.assertFalse(self._risk_exception(), "The customer is back under its limit")

    def _big_order(self, confirmed=2000.0, qty=1.0):
        order, approval = self._approved_confirmed(2000.0, confirmed=confirmed, qty=qty)
        self.assertTrue(self._risk_exception())
        return order, approval

    def _request_renewal(self, order, reason="Customer added an urgent line"):
        action = order.with_user(self.salesman).action_request_credit_renewal()
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.salesman).browse(action["res_id"])
        )
        wizard.credit_approval_reason = reason
        wizard.action_request_credit_approval()
        return order.sudo().credit_approval_ids.sorted("id")[-1:]

    # ------------------------------------------------------------------

    def test_01_over_ceiling_while_customer_over_limit_is_held(self):
        order, approval = self._big_order()
        self._add_line(order, 200.0)
        self.assertTrue(self._risk_exception())
        self.assertHeld(order)
        self.assertAlmostEqual(approval.amount_requested, 2000.0)

    def test_02_over_ceiling_after_pay_down_is_still_held(self):
        order, approval = self._big_order()
        self._add_line(order, 200.0)
        self._pay_down()
        self.assertHeld(order)
        # No role, bypass or override lifts the order-specific ceiling.
        self.assertHeld(order, user=self.controller)
        pickings = self._open_pickings(order)
        for user in (self.stock_user, self.controller):
            with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
                self._rpc(user, pickings, "button_validate", {"bypass_risk": True})
        with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
            pickings.move_ids.with_user(self.stock_user)._action_done()
        self.assertAlmostEqual(approval.amount_requested, 2000.0)
        self.assertEqual(order.sudo().credit_approval_id, approval)

    def test_03_within_ceiling_after_pay_down_delivers(self):
        order, approval = self._big_order(confirmed=1800.0)
        self._add_line(order, 150.0)
        self._pay_down()
        self.assertFalse(order.credit_ceiling_exceeded)
        self.assertIs(self._validate(self._open_pickings(order)), True)
        self.assertFalse(self._open_pickings(order))
        self.assertEqual(approval.state, "used")

    def test_04_renewal_sets_a_new_ceiling_without_changing_the_old_one(self):
        order, first = self._big_order(confirmed=1800.0, qty=2.0)
        self._add_line(order, 400.0)
        self._pay_down()
        self.assertHeld(order)
        renewal = self._approve(self._request_renewal(order))
        self.assertTrue(renewal.is_renewal)
        self.assertAlmostEqual(renewal.amount_requested, 2200.0)
        self.assertFalse(order.credit_ceiling_exceeded)
        # Partial delivery uses the renewal.
        picking = self._open_pickings(order)
        result = self._validate(picking, qty=1.0)
        Form.from_action(self.env, result).save().with_user(self.stock_user).process()
        self.assertEqual(renewal.state, "used")
        self.assertEqual(order.sudo().credit_approval_id, renewal)
        # Beyond the renewed amount the backorder is held again.
        self._add_line(order, 100.0)
        self.assertHeld(order)
        self.assertAlmostEqual(first.amount_requested, 2000.0)
        self.assertAlmostEqual(renewal.amount_requested, 2200.0)

    def test_05_expired_renewal_does_not_lift_the_ceiling(self):
        order, _approval = self._big_order()
        self._add_line(order, 200.0)
        self._pay_down()
        renewal = self._approve(self._request_renewal(order))
        with freeze_time(fields.Datetime.now() + timedelta(days=8)):
            self.assertTrue(renewal.is_expired)
            self.assertHeld(order)
        self.assertEqual(renewal.state, "approved")

    def test_06_partial_delivery_and_backorder_respect_the_ceiling(self):
        order, _approval = self._big_order(qty=2.0)
        picking = self._open_pickings(order)
        result = self._validate(picking, qty=1.0)
        Form.from_action(self.env, result).save().with_user(self.stock_user).process()
        self.assertEqual(picking.state, "done")
        self._pay_down()
        self._add_line(order, 200.0)
        self.assertHeld(order)
        self._approve(self._request_renewal(order))
        backorders = self._open_pickings(order)
        self.assertIs(self._validate(backorders), True)
        self.assertFalse(self._open_pickings(order))

    def test_07_unrelated_orders_and_customers_are_not_held(self):
        order, _approval = self._big_order()
        self._add_line(order, 200.0)
        self._pay_down()
        other_customer = self._create_order(400.0, partner=self.other_partner)
        self.assertIs(self._confirm(other_customer), True)
        held = self._open_pickings(order)
        older = self._open_pickings(self.older)
        # Validated together with the held order, the batch is refused and names it.
        with self.assertRaisesRegex(UserError, order.name):
            self._validate(held | older)
        # On their own, the same customer's other order and another customer deliver.
        self.assertIs(self._validate(older), True)
        self.assertIs(self._validate(self._open_pickings(other_customer)), True)
        self.assertEqual(older.state, "done")
        self.assertTrue(all(p.state != "done" for p in held))

    def test_08_injected_transfer_over_the_ceiling_is_refused(self):
        order, _approval = self._big_order()
        self._add_line(order, 200.0)
        self._pay_down()
        held = self._open_pickings(order)
        older = self._open_pickings(self.older)
        for move in (held | older).move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        context = {"picking_ids_not_to_backorder": held.ids}
        with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
            self._rpc(self.stock_user, older, "button_validate", context)
        self.assertTrue(all(p.state != "done" for p in held))

    def test_09_reducing_the_order_back_under_the_ceiling_releases_it(self):
        order, _approval = self._big_order(confirmed=1800.0)
        self._add_line(order, 400.0)
        self._pay_down()
        self.assertHeld(order)
        added = order.order_line.sorted("id")[-1:]
        self._set_line(added, 1.0, 100.0)
        self.assertFalse(order.credit_ceiling_exceeded)
        self.assertIs(self._validate(self._open_pickings(order)), True)
