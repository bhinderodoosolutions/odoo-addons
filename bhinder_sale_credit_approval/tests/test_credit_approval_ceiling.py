from datetime import timedelta

from freezegun import freeze_time

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import CEILING_MESSAGE, WIZARD_MODEL, CreditApprovalCommon


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalCeiling(CreditApprovalCommon):
    """The approved amount stays a hard ceiling after confirmation.

    Delivery coverage holds only while the order total, measured at the rate recorded at
    confirmation (currency rule), stays within the approved amount. Beyond it, deliveries
    are held until a renewed approval is approved and used.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.small_order = CreditApprovalCommon._create_order(cls, 600.0)
        cls.small_order.with_user(cls.salesman).action_confirm()

    def assertDelivers(self, order):
        pickings = self._open_pickings(order)
        self.assertTrue(pickings)
        self.assertIs(self._validate(pickings), True)
        self.assertTrue(all(p.state == "done" for p in pickings))

    # ------------------------------------------------------------------
    # Ceiling
    # ------------------------------------------------------------------

    def test_01_added_line_within_ceiling_delivers(self):
        order, approval = self._approved_confirmed(3000.0, confirmed=2500.0)
        self._add_line(order, 400.0)
        self.assertAlmostEqual(order.amount_total, 2900.0)
        self.assertFalse(order.credit_ceiling_exceeded)
        self.assertDelivers(order)
        self.assertEqual(order.sudo().credit_approval_id, approval)

    def test_02_added_line_beyond_ceiling_is_held(self):
        order, approval = self._approved_confirmed(3000.0, confirmed=2500.0)
        self._add_line(order, 600.0)
        self.assertHeld(order)
        self.assertEqual(approval.state, "used", "The approved amount is not expanded")
        self.assertAlmostEqual(approval.amount_requested, 3000.0)
        # A forged bypass does not help either.
        pickings = self._open_pickings(order)
        with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
            self._rpc(
                self.stock_user,
                pickings,
                "button_validate",
                {"bypass_risk": True},
            )

    def test_03_quantity_increase_within_then_beyond_ceiling(self):
        order, _approval = self._approved_confirmed(3000.0, confirmed=2000.0, qty=2.0)
        self._set_line(order.order_line, 3.0, 1000.0)
        self.assertAlmostEqual(order.amount_total, 3000.0)
        self.assertDelivers(order)
        self._set_line(order.order_line, 4.0, 1000.0)
        self.assertHeld(order)

    def test_04_partial_delivery_backorder_then_change(self):
        order, _approval = self._approved_confirmed(3000.0, confirmed=2000.0, qty=2.0)
        picking = self._open_pickings(order)
        result = self._validate(picking, qty=1.0)
        self.assertEqual(result.get("res_model"), "stock.backorder.confirmation")
        Form.from_action(self.env, result).save().with_user(self.stock_user).process()
        self.assertEqual(picking.state, "done")
        backorder = self._open_pickings(order)
        self.assertEqual(len(backorder), 1)
        self._add_line(order, 1200.0)
        self.assertHeld(order)

    def test_05_rate_moves_after_confirmation(self):
        # 6000 foreign = 3000 approved; confirmed at 5600 foreign = 2800 at rate 2.0.
        order, approval = self._approved_confirmed(
            6000.0,
            confirmed=5600.0,
            currency=self.foreign_currency,
        )
        self.assertAlmostEqual(approval.credit_rate, 0.5)
        # The foreign currency strengthens afterwards: today 5600 / 1.5 = 3733 > 3000.
        self._set_rate(self.foreign_currency, 1.5, self.today - timedelta(days=1))
        # Measured at the confirmation rate: 5900 * 0.5 = 2950 <= 3000.
        self._add_line(order, 300.0)
        self.assertFalse(order.credit_ceiling_exceeded)
        self.assertDelivers(order)
        # 6100 * 0.5 = 3050 > 3000.
        self._add_line(order, 200.0)
        self.assertHeld(order)

    # ------------------------------------------------------------------
    # Several orders and transfers
    # ------------------------------------------------------------------

    def test_06_mixed_covered_and_held_transfers(self):
        big, _approval = self._approved_confirmed(1500.0)
        covered = self._open_pickings(big)
        held = self._open_pickings(self.small_order)
        both = covered | held
        with self.assertRaises(UserError) as error:
            self._validate(both)
        self.assertIn(held.name, str(error.exception))
        self.assertTrue(all(p.state != "done" for p in both))
        # Reservation is per transfer: the covered one is processed, the held one is not.
        self.assertRiskWizard(both.with_user(self.stock_user).action_assign())
        self.assertIs(self._validate(covered), True)
        self.assertEqual(covered.state, "done")
        self.assertRiskWizard(self._validate(held))
        self.assertNotEqual(held.state, "done")

    def test_07_other_customer_in_the_same_validation_is_not_affected(self):
        big, _approval = self._approved_confirmed(1500.0)
        other = self._create_order(400.0, partner=self.other_partner)
        self.assertIs(self._confirm(other), True)
        pickings = self._open_pickings(big) | self._open_pickings(other)
        self.assertIs(self._validate(pickings), True)
        self.assertTrue(all(p.state == "done" for p in pickings))

    def test_08_order_over_its_ceiling_does_not_hold_another_approved_order(self):
        first, _a1 = self._approved_confirmed(3000.0, confirmed=2500.0)
        second, _a2 = self._approved_confirmed(1500.0)
        self._add_line(first, 1000.0)
        self.assertHeld(first)
        self.assertFalse(second.credit_ceiling_exceeded)
        self.assertDelivers(second)

    def test_09_batch_transfers(self):
        big, _approval = self._approved_confirmed(1500.0)
        covered = self._open_pickings(big)
        held = self._open_pickings(self.small_order)
        for move in (covered | held).move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        Batch = self.env["stock.picking.batch"].with_user(self.stock_user)
        mixed = Batch.create({"picking_ids": [Command.set((covered | held).ids)]})
        mixed.action_confirm()
        with self.assertRaises(UserError):
            mixed.action_done()
        self.assertNotEqual(covered.state, "done")
        mixed.picking_ids = [Command.unlink(held.id)]
        mixed.action_done()
        self.assertEqual(covered.state, "done")
        self.assertNotEqual(held.state, "done")

    def test_10_returns_and_unrelated_transfers_are_not_covered(self):
        big, _approval = self._approved_confirmed(1500.0)
        delivery = self._open_pickings(big)
        self.assertDelivers(big)
        returned = delivery.with_user(self.stock_user)._create_return()
        self.assertEqual(returned._credit_sale_order(), big)
        self.assertFalse(returned._credit_covered()[0])
        internal = self.env["stock.picking"].create(
            {
                "picking_type_id": self.warehouse.int_type_id.id,
                "partner_id": self.partner.id,
                "location_id": self.warehouse.lot_stock_id.id,
                "location_dest_id": self.warehouse.lot_stock_id.id,
            },
        )
        self.assertFalse(internal._credit_covered()[0])

    # ------------------------------------------------------------------
    # Renewal
    # ------------------------------------------------------------------

    def _request_renewal(self, order, reason="Customer added an urgent line"):
        action = order.with_user(self.salesman).action_request_credit_renewal()
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.salesman).browse(action["res_id"])
        )
        self.assertTrue(wizard.can_request_credit_approval)
        # Its own title and heading, not OCA's "Partner risk exceeded".
        self.assertTrue(wizard.is_credit_renewal)
        self.assertEqual(action["name"], "Credit renewal needed")
        wizard.credit_approval_reason = reason
        wizard.action_request_credit_approval()
        return order.sudo().credit_approval_ids.sorted("id")[-1:]

    def test_11_renewal_rejected_expired_then_used(self):
        order, first = self._approved_confirmed(3000.0, confirmed=2500.0)
        self._add_line(order, 1000.0)
        self.assertHeld(order)
        # Rejected renewal: still held.
        renewal = self._request_renewal(order)
        self.assertTrue(renewal.is_renewal)
        self.assertAlmostEqual(renewal.amount_requested, 3500.0)
        renewal.with_user(self.controller).decision_note = "Pay the open invoice first"
        renewal.with_user(self.controller).action_reject()
        self.assertHeld(order)
        # Approved renewal that expires before use: still held.
        renewal = self._approve(self._request_renewal(order, "Invoice paid"))
        with freeze_time(fields.Datetime.now() + timedelta(days=8)):
            with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
                self._validate(self._open_pickings(order))
            self.assertEqual(renewal.state, "approved")
        # A fresh approved renewal is used by the next delivery and becomes the ceiling.
        renewal = self._approve(self._request_renewal(order, "Confirmed again"))
        self.assertDelivers(order)
        self.assertEqual(renewal.state, "used")
        self.assertEqual(first.state, "used")
        self.assertEqual(order.sudo().credit_approval_id, renewal)
        self.assertAlmostEqual(renewal.credit_rate, 1.0)
        self.assertFalse(order.credit_ceiling_exceeded)

    def test_12_renewal_only_when_over_the_ceiling(self):
        order, _approval = self._approved_confirmed(3000.0, confirmed=2500.0)
        with self.assertRaises(UserError):
            order.with_user(self.salesman).action_request_credit_renewal()
        with self.assertRaises(UserError):
            self.env["sale.credit.approval"].with_user(self.salesman).create(
                {"order_id": order.id, "reason": "Just in case"},
            )
        # An order confirmed without any approval has no ceiling to renew.
        with self.assertRaises(UserError):
            self.small_order.with_user(self.salesman).action_request_credit_renewal()

    def test_13_renewal_wizard_hides_continue(self):
        order, _approval = self._approved_confirmed(3000.0, confirmed=2500.0)
        self._add_line(order, 1000.0)
        action = order.with_user(self.controller).action_request_credit_renewal()
        wizard = (
            self.env[WIZARD_MODEL].with_user(self.controller).browse(action["res_id"])
        )
        self.assertFalse(wizard.continue_method)
        with self.assertRaises(UserError):
            wizard.button_continue()


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalMultiStep(CreditApprovalCommon):
    """Two- and three-step deliveries of an approved order."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.storable = cls.env["product.product"].create(
            {
                "name": "CRA Storable",
                "type": "consu",
                "is_storable": True,
                "list_price": 100.0,
                "taxes_id": [Command.clear()],
            },
        )
        cls.env["stock.quant"]._update_available_quantity(
            cls.storable,
            cls.warehouse.lot_stock_id,
            10.0,
        )

    def _run_steps(self, steps, expected_transfers):
        # Odoo 20 creates each next step when the previous one is validated.
        self.warehouse.delivery_steps = steps
        order, _approval = self._approved_confirmed(
            1500.0,
            qty=2.0,
            product=self.storable,
        )
        self.assertTrue(self.partner.with_company(self.company).risk_exception)
        done = self.env["stock.picking"]
        for _step in range(expected_transfers):
            picking = self._open_pickings(order).with_user(self.stock_user)
            self.assertEqual(len(picking), 1)
            self.assertEqual(picking._credit_sale_order(), order)
            self.assertTrue(picking._credit_covered()[0])
            self.assertIs(picking.action_assign(), True)
            self.assertEqual(picking.state, "assigned", picking.name)
            self.assertIs(self._validate(picking), True)
            self.assertEqual(picking.state, "done", picking.name)
            done |= picking
        self.assertFalse(self._open_pickings(order))
        self.assertEqual(len(done), expected_transfers)
        self.assertEqual(
            set(done.mapped("picking_type_code")),
            {"internal", "outgoing"},
        )

    def test_01_two_step_delivery(self):
        self._run_steps("pick_ship", 2)

    def test_02_three_step_delivery(self):
        self._run_steps("pick_pack_ship", 3)

    def test_03_pick_step_is_held_over_the_ceiling(self):
        self.warehouse.delivery_steps = "pick_ship"
        order, _approval = self._approved_confirmed(
            1500.0,
            confirmed=1400.0,
            qty=2.0,
            product=self.storable,
        )
        self._add_line(order, 300.0)
        self.assertEqual(
            set(self._open_pickings(order).mapped("picking_type_code")),
            {"internal"},
        )
        self.assertHeld(order)
