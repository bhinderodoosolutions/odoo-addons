from odoo import models
from odoo.exceptions import UserError

from .credit_bypass import credit_bypass_grant, is_granted, is_risk_manager

# Stock operations an approval can cover: the order's own pick, pack and delivery steps,
# including multi-step deliveries. Receipts, returns (from a customer location) and other flows are never covered.
COVERED_PICKING_TYPES = ("outgoing", "internal")
COVERED_SOURCE_USAGES = ("internal", "transit")
# Operations the per-order ceiling holds: reservation and validation of the order's transfers.
CEILING_METHODS = ("action_assign", "button_validate")


def _single_order(orders):
    return orders if len(orders) == 1 else orders.browse()


def _in_order_scope(picking_type_code, source_usage):
    """True for the order's own pick, pack and delivery steps (not receipts or returns)."""
    return (
        picking_type_code in COVERED_PICKING_TYPES
        and source_usage in COVERED_SOURCE_USAGES
    )


def _raise_if_over_ceiling(orders):
    """Per-order ceiling: refuse when any of ``orders`` is above its approved credit amount."""
    messages = [order._credit_ceiling_block_message() for order in orders]
    messages = [message for message in messages if message]
    if messages:
        raise UserError("\n".join(messages))


class StockPicking(models.Model):
    _inherit = "stock.picking"

    def _credit_sale_order(self):
        """The one sales order this transfer belongs to, if any.

        Odoo 20 only sets ``sale_id`` on the final delivery step; earlier pick and pack steps
        are linked to the order through their stock references.
        """
        self.ensure_one()
        picking = self.sudo()
        return _single_order(picking.sale_id or picking.reference_ids.sale_ids)

    def _credit_risk_blocked(self, method):
        """Transfers that OCA's check in ``method`` would stop (stock_financial_risk)."""

        def blocked(picking):
            if not picking.partner_id.commercial_partner_id.risk_exception:
                return False
            return (
                method == "action_assign"
                or picking.location_dest_id.usage == "customer"
            )

        return self.filtered(lambda picking: blocked(picking.sudo()))

    def _credit_trusted_bypass(self, method):
        """``bypass_risk`` is honoured for managers, or when every transfer it would
        unblock belongs to an order covered by a server-side grant."""
        if is_risk_manager(self.env):
            return True
        order_ids = {
            picking._credit_sale_order().id or None
            for picking in self._credit_risk_blocked(method)
        }
        return is_granted(order_ids)

    def _credit_covered(self):
        """Return (covered transfers, {order: (approval, rate)}) under delivery coverage and the per-order ceiling."""
        covered = self.browse()
        coverage = {}
        for picking in self:
            sudo_picking = picking.sudo()
            if not _in_order_scope(
                sudo_picking.picking_type_code,
                sudo_picking.location_id.usage,
            ):
                continue
            order = picking._credit_sale_order()
            if not order:
                continue
            if order not in coverage:
                coverage[order] = order._credit_delivery_approval()
            if coverage[order][0]:
                covered |= picking
        return covered, {order: cov for order, cov in coverage.items() if cov[0]}

    def _credit_ceiling_orders(self):
        """Orders whose own transfers are in ``self`` (per-order ceiling scope)."""
        orders = self.env["sale.order"].sudo()
        for picking in self.sudo():
            if _in_order_scope(picking.picking_type_code, picking.location_id.usage):
                orders |= picking._credit_sale_order()
        return orders

    def _credit_call(self, method):
        if method in CEILING_METHODS:
            # Ceiling first: no bypass, grant or manager role lifts the order-specific ceiling.
            _raise_if_over_ceiling(self._credit_ceiling_orders())
        pickings = self
        if self.env.context.get("bypass_risk") and not self._credit_trusted_bypass(
            method,
        ):
            pickings = self.with_context(bypass_risk=False)
        if pickings.env.context.get("bypass_risk"):
            return getattr(super(StockPicking, pickings), method)()
        covered, coverage = pickings._credit_covered()
        if not covered:
            return getattr(super(StockPicking, pickings), method)()
        others = pickings - covered
        blocked = others._credit_risk_blocked(method)
        if not blocked:
            return pickings._credit_call_covered(method, coverage)
        if method == "button_validate":
            raise UserError(
                self.env._(
                    "These transfers are on credit hold and cannot be validated together "
                    "with credit-approved ones: %s. Validate the credit-approved transfers "
                    "separately.",
                    ", ".join(blocked.mapped("name")),
                ),
            )
        # Confirmation and reservation are per transfer: process the covered ones and let
        # OCA handle the rest (it may return its risk wizard for them).
        covered_res = covered._credit_call_covered(method, coverage)
        others_res = getattr(super(StockPicking, others), method)()
        return covered_res if others_res is True else others_res

    def _credit_call_covered(self, method, coverage):
        for order, (approval, rate) in coverage.items():
            if approval.state == "approved":
                order._credit_use_renewal(approval, rate)
        orders = self.env["sale.order"].browse([order.id for order in coverage])
        with credit_bypass_grant(orders.ids):
            return getattr(
                super(StockPicking, self.with_context(bypass_risk=True)),
                method,
            )()

    def action_confirm(self):
        return self._credit_call("action_confirm")

    def action_assign(self):
        return self._credit_call("action_assign")

    def button_validate(self):
        return self._credit_call("button_validate")


class StockMove(models.Model):
    _inherit = "stock.move"

    def _credit_trusted_bypass(self):
        """Bypass check at the last OCA check: ``bypass_risk`` reaching ``_action_done`` is honoured
        only for managers, or when every move it would unblock belongs to a granted order.
        This also neutralises transfers injected through other context keys (for example
        ``picking_ids_not_to_backorder`` in ``stock.picking.button_validate``)."""
        if is_risk_manager(self.env):
            return True
        order_ids = set()
        for move in self.sudo():
            if (
                move.location_dest_id.usage == "customer"
                and move.partner_id.commercial_partner_id.risk_exception
            ):
                orders = move.sale_line_id.order_id or move.reference_ids.sale_ids
                order_ids.add(_single_order(orders).id or None)
        return is_granted(order_ids)

    def _credit_ceiling_orders(self):
        orders = self.env["sale.order"].sudo()
        for move in self.sudo():
            if _in_order_scope(move.picking_type_id.code, move.location_id.usage):
                orders |= _single_order(
                    move.sale_line_id.order_id or move.reference_ids.sale_ids,
                )
        return orders

    def _action_done(self, cancel_backorder=False):
        # Ceiling at the last step: also covers transfers that reach _action_done without going
        # through the picking checks (e.g. added through context keys).
        _raise_if_over_ceiling(self._credit_ceiling_orders())
        moves = self
        if self.env.context.get("bypass_risk") and not self._credit_trusted_bypass():
            moves = self.with_context(bypass_risk=False)
        return super(StockMove, moves)._action_done(cancel_backorder=cancel_backorder)
