from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

# OCA's own continuation targets (sale_financial_risk, stock_financial_risk,
# account_financial_risk). Anything else is refused: OCA calls ``continue_method`` with
# ``getattr`` on any record the wizard points to.
ALLOWED_CONTINUE_METHODS = {
    "sale.order": {"action_confirm"},
    "stock.picking": {"action_confirm", "action_assign", "button_validate"},
    "account.move": {"action_post"},
}


class PartnerRiskExceededWiz(models.TransientModel):
    _inherit = "partner.risk.exceeded.wiz"

    credit_approval_reason = fields.Text(string="Reason for Approval")
    can_request_credit_approval = fields.Boolean(
        compute="_compute_can_request_credit_approval",
    )
    is_credit_renewal = fields.Boolean(compute="_compute_is_credit_renewal")

    def _credit_approval_order(self):
        """The order a credit approval would be requested for from this wizard, if any."""
        self.ensure_one()
        origin = self.origin_reference
        if not origin:
            return self.env["sale.order"]
        if origin._name == "sale.order":
            if self.continue_method == "action_confirm" and origin.state in (
                "draft",
                "sent",
            ):
                return origin
            # Ceiling renewal, opened from the order (no operation to continue).
            if not self.continue_method and origin._credit_needs_renewal():
                return origin
            return origin.browse()
        if (
            origin._name == "stock.picking"
            and self.continue_method in ALLOWED_CONTINUE_METHODS["stock.picking"]
        ):
            # A confirmed order that grew beyond its approved amount needs a renewal.
            order = origin._credit_sale_order()
            if order and order._credit_needs_renewal():
                return order.with_env(self.env)
        return self.env["sale.order"]

    @api.depends("origin_reference", "continue_method")
    def _compute_can_request_credit_approval(self):
        can_create = self.env["sale.credit.approval"].has_access("create")
        for wizard in self:
            wizard.can_request_credit_approval = bool(
                can_create and wizard._credit_approval_order(),
            )

    @api.depends("origin_reference", "continue_method")
    def _compute_is_credit_renewal(self):
        """Ceiling renewal opened from the order: the customer may well be within its limit, so
        the view replaces OCA's "The partner has exceeded his risk"."""
        for wizard in self:
            origin = wizard.origin_reference
            wizard.is_credit_renewal = bool(
                origin
                and origin._name == "sale.order"
                and not wizard.continue_method
                and origin._credit_needs_renewal(),
            )

    def action_show(self):
        action = super().action_show()
        if self.is_credit_renewal:
            action["name"] = self.env._("Credit renewal needed")
        return action

    def action_request_credit_approval(self):
        self.ensure_one()
        order = self._credit_approval_order()
        if not order:
            raise UserError(
                self.env._(
                    "Credit approval can only be requested for quotations, or for confirmed "
                    "orders that grew beyond their approved amount.",
                ),
            )
        approval = self.env["sale.credit.approval"].create(
            {
                "order_id": order.id,
                "reason": self.credit_approval_reason,
            },
        )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._(
                    "Credit approval %s requested. Credit Control has been notified.",
                    approval.name,
                ),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }

    def button_continue(self):
        """OCA only hides this button in the view. Enforce it on the server.

        The sales order override itself is audited by ``sale.order.action_confirm`` from
        server data (acting user, server-computed risk message), never from this wizard.
        """
        self.ensure_one()
        if not self.env["sale.credit.approval"]._credit_is_risk_manager():
            raise AccessError(
                self.env._(
                    "Only Financial Risk Managers can continue past a credit risk warning.",
                ),
            )
        origin = self.origin_reference
        if not origin or self.continue_method not in ALLOWED_CONTINUE_METHODS.get(
            origin._name,
            (),
        ):
            raise UserError(
                self.env._("This risk warning cannot continue that operation."),
            )
        return super().button_continue()
