from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import WIZARD_MODEL, CreditApprovalCommon


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalStock(CreditApprovalCommon):
    """Delivery coverage: a used approval covers its own order's deliveries and backorders;
    other deliveries to the customer stay under OCA's risk block."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Confirmed while within the limit, before the big order.
        cls.small_order = cls._create_order_cls(600.0)
        cls.small_order.with_user(cls.salesman).action_confirm()

    @classmethod
    def _create_order_cls(cls, amount, qty=1.0):
        return CreditApprovalCommon._create_order(cls, amount, qty=qty)

    def _approved_big_order(self):
        order = self._create_order(1000.0, qty=2.0)
        self._approve(self._request(order))
        self.assertIs(self._confirm(order), True)
        partner = self.partner.with_company(self.company)
        self.assertTrue(
            partner.risk_exception,
            "Customer is over its limit after confirmation",
        )
        return order

    def _validate(self, picking, qty=None):
        picking = picking.with_user(self.stock_user)
        for move in picking.move_ids:
            move.quantity = qty if qty is not None else move.product_uom_qty
            move.picked = True
        return picking.button_validate()

    def test_01_hold_has_nothing_to_deliver(self):
        pending = self._create_order(1500.0)
        self._request(pending)
        self.assertFalse(pending.picking_ids)
        rejected = self._create_order(1500.0)
        approval = self._request(rejected)
        approval.with_user(self.controller).decision_note = "No"
        approval.with_user(self.controller).action_reject()
        self.assertFalse(rejected.picking_ids)

    def test_02_approved_order_delivers(self):
        order = self._approved_big_order()
        picking = order.picking_ids
        self.assertEqual(len(picking), 1)
        self._validate(picking)
        self.assertEqual(picking.state, "done")

    def test_03_other_delivery_stays_blocked(self):
        self._approved_big_order()
        picking = self.small_order.picking_ids
        result = self._validate(picking)
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("res_model"), WIZARD_MODEL)
        self.assertNotEqual(picking.state, "done")
        with self.assertRaises(UserError):
            picking.move_ids.with_user(self.stock_user)._action_done()

    def test_04_backorder_of_approved_order_delivers(self):
        order = self._approved_big_order()
        picking = order.picking_ids
        result = self._validate(picking, qty=1.0)
        self.assertEqual(result.get("res_model"), "stock.backorder.confirmation")
        wizard = Form.from_action(self.env, result).save()
        wizard.with_user(self.stock_user).process()
        self.assertEqual(picking.state, "done")
        backorder = order.picking_ids - picking
        self.assertEqual(len(backorder), 1)
        self._validate(backorder)
        self.assertEqual(backorder.state, "done")
