from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_datetime

from .credit_bypass import RISK_MANAGER_GROUP, is_risk_manager

# Set by the server from the order and the partner's risk position; never taken from the client.
SERVER_FIELDS = {
    "name",
    "company_id",
    "is_renewal",
    "partner_id",
    "requested_by_id",
    "requested_on",
    "currency_id",
    "order_currency_id",
    "order_amount_total",
    "amount_requested",
    "credit_limit_snapshot",
    "risk_total_snapshot",
    "risk_sale_order_snapshot",
    "risk_invoice_open_snapshot",
    "risk_invoice_unpaid_snapshot",
    "exception_msg",
}
# Only changed by the decision methods (as superuser), never by a direct write.
DECISION_FIELDS = {
    "state",
    "decided_by_id",
    "decided_on",
    "valid_until",
    "used_on",
    "credit_rate",
}
# Stripped from ordinary (non-superuser) create values (the decision note is the decider's).
CREATE_STRIPPED_FIELDS = SERVER_FIELDS | DECISION_FIELDS | {"decision_note", "user_id"}
IMMUTABLE_FIELDS = SERVER_FIELDS | DECISION_FIELDS | {"order_id", "reason", "user_id"}


class SaleCreditApproval(models.Model):
    _name = "sale.credit.approval"
    _description = "Sales Credit Approval"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "id desc"
    _check_company_auto = True

    name = fields.Char(readonly=True, copy=False, default="/")
    order_id = fields.Many2one(
        comodel_name="sale.order",
        string="Sales Order",
        required=True,
        readonly=True,
        index=True,
        # Keep the audit trail: an order with credit requests cannot be deleted (cancel it instead).
        ondelete="restrict",
        check_company=True,
    )
    # A snapshot, not a related field: the approval stays bound to the company it was granted
    # in, even if the quotation is later moved to another company.
    company_id = fields.Many2one(
        comodel_name="res.company",
        required=True,
        readonly=True,
        index=True,
    )
    user_id = fields.Many2one(
        related="order_id.user_id",
        string="Salesperson",
        store=True,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Customer",
        readonly=True,
        index=True,
    )
    requested_by_id = fields.Many2one(comodel_name="res.users", readonly=True)
    requested_on = fields.Datetime(readonly=True)
    reason = fields.Text(required=True, readonly=True)
    is_renewal = fields.Boolean(
        string="Renewal",
        readonly=True,
        help="Requested for a confirmed order whose total grew beyond its approved amount "
        "(per-order ceiling). Used when the next delivery step is processed.",
    )

    order_currency_id = fields.Many2one(comodel_name="res.currency", readonly=True)
    order_amount_total = fields.Monetary(
        currency_field="order_currency_id",
        readonly=True,
    )
    currency_id = fields.Many2one(
        comodel_name="res.currency",
        string="Credit Currency",
        readonly=True,
        help="The customer's credit-limit (risk) currency when the request was made.",
    )
    amount_requested = fields.Monetary(
        currency_field="currency_id",
        readonly=True,
        help="Order total converted to the credit currency on the request date. "
        "Confirmation is allowed only while the order, converted on the confirmation date, "
        "stays within this amount.",
    )
    credit_limit_snapshot = fields.Monetary(
        string="Credit Limit",
        currency_field="currency_id",
        readonly=True,
    )
    risk_total_snapshot = fields.Monetary(
        string="Total Risk",
        currency_field="currency_id",
        readonly=True,
    )
    risk_sale_order_snapshot = fields.Monetary(
        string="Open Sales Orders",
        currency_field="currency_id",
        readonly=True,
    )
    risk_invoice_open_snapshot = fields.Monetary(
        string="Open Invoices",
        currency_field="currency_id",
        readonly=True,
        help="Posted invoices not yet due, at the time of the request.",
    )
    risk_invoice_unpaid_snapshot = fields.Monetary(
        string="Overdue Invoices",
        currency_field="currency_id",
        readonly=True,
    )
    exception_msg = fields.Text(string="Risk Message", readonly=True)

    state = fields.Selection(
        selection=[
            ("pending", "Pending"),
            ("approved", "Approved"),
            ("rejected", "Rejected"),
            ("used", "Used"),
            ("cancelled", "Cancelled"),
        ],
        default="pending",
        required=True,
        readonly=True,
        index=True,
        tracking=True,
    )
    decided_by_id = fields.Many2one(
        comodel_name="res.users",
        readonly=True,
        tracking=True,
    )
    decided_on = fields.Datetime(readonly=True)
    decision_note = fields.Text(tracking=True)
    valid_until = fields.Datetime(readonly=True)
    used_on = fields.Datetime(readonly=True)
    credit_rate = fields.Float(
        string="Rate Used",
        readonly=True,
        help="Order-currency to credit-currency rate applied when the approval was used "
        "(currency rule). Later changes to the order are measured at this rate against the "
        "approved amount (per-order ceiling).",
    )
    is_expired = fields.Boolean(
        compute="_compute_is_expired",
        search="_search_is_expired",
    )
    decision_delay_hours = fields.Float(
        string="Decision Time (h)",
        compute="_compute_decision_delay_hours",
        store=True,
    )

    _pending_order_unique = models.UniqueIndex(
        "(order_id) WHERE state = 'pending'",
        "This order already has a pending credit approval request.",
    )

    @api.depends("state", "valid_until")
    def _compute_is_expired(self):
        now = fields.Datetime.now()
        for approval in self:
            approval.is_expired = bool(
                approval.state == "approved"
                and approval.valid_until
                and approval.valid_until < now,
            )

    def _search_is_expired(self, operator, value):
        if operator not in ("=", "!=") or not isinstance(value, bool):
            raise UserError(self.env._("Unsupported search on expiry."))
        expired = [
            ("state", "=", "approved"),
            ("valid_until", "<", fields.Datetime.now()),
        ]
        positive = (operator == "=") == value
        return expired if positive else ["!", "&", *expired]

    @api.depends("requested_on", "decided_on")
    def _compute_decision_delay_hours(self):
        for approval in self:
            if approval.requested_on and approval.decided_on:
                delta = approval.decided_on - approval.requested_on
                approval.decision_delay_hours = delta.total_seconds() / 3600.0
            else:
                approval.decision_delay_hours = 0.0

    # ------------------------------------------------------------------
    # Create / write protection
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        internal = self.env.su and self.env.context.get("credit_approval_internal")
        for vals in vals_list:
            if not self.env.su:
                for field_name in CREATE_STRIPPED_FIELDS:
                    vals.pop(field_name, None)
            order = self.env["sale.order"].browse(vals.get("order_id"))
            if not order.exists():
                raise UserError(self.env._("A credit approval needs a sales order."))
            if not internal:
                self._check_request_allowed(order, vals.get("reason"))
            computed = order._prepare_credit_approval_values()
            if internal:
                # Internal records (direct overrides) may set decision fields explicitly.
                computed = {k: v for k, v in computed.items() if k not in vals}
            vals.update(computed)
            vals["name"] = (
                self.env["ir.sequence"].sudo().next_by_code("sale.credit.approval")
                or "/"
            )
        approvals = super().create(vals_list)
        if not internal:
            for approval in approvals:
                approval._after_request()
        return approvals

    def write(self, vals):
        if not self.env.su:
            touched = set(vals) & IMMUTABLE_FIELDS
            if touched:
                raise UserError(
                    self.env._(
                        "Credit approvals can only be changed through their Approve and "
                        "Reject actions (fields: %s).",
                        ", ".join(sorted(touched)),
                    ),
                )
            if "decision_note" in vals:
                self._check_can_decide()
                if any(approval.state != "pending" for approval in self):
                    raise UserError(
                        self.env._(
                            "The decision note can only be edited while pending.",
                        ),
                    )
        return super().write(vals)

    # ------------------------------------------------------------------
    # Request
    # ------------------------------------------------------------------

    @api.model
    def _check_request_allowed(self, order, reason):
        if not (reason or "").strip():
            raise UserError(
                self.env._("Please give a reason for the credit approval request."),
            )
        if order.state not in ("draft", "sent") and not (
            order.state == "sale" and order._credit_needs_renewal()
        ):
            raise UserError(
                self.env._(
                    "Only quotations, or confirmed orders that grew beyond their approved "
                    "credit amount, can be sent for credit approval.",
                ),
            )
        pending = self.sudo().search_count(
            [("order_id", "=", order.id), ("state", "=", "pending")],
            limit=1,
        )
        if pending:
            raise UserError(
                self.env._(
                    "Order %s already has a pending credit approval request.",
                    order.name,
                ),
            )
        responsible = order.company_id.credit_approval_responsible_id
        if not responsible:
            raise UserError(
                self.env._(
                    "No credit approval responsible is configured for %s. Set one in "
                    "Settings > Invoicing > Financial Risk.",
                    order.company_id.name,
                ),
            )
        if not responsible.has_group(RISK_MANAGER_GROUP):
            raise UserError(
                self.env._(
                    "The credit approval responsible (%s) is not a Financial Risk Manager.",
                    responsible.name,
                ),
            )

    def _after_request(self):
        self.ensure_one()
        approval = self.sudo()
        # A new request replaces any earlier unused approval of the same order.
        previous = approval.order_id.credit_approval_ids.filtered(
            lambda a: a.state == "approved" and a != approval,
        )
        if previous:
            previous._set_cancelled(
                self.env._("Replaced by request %s.", approval.name),
            )
        responsible = approval.company_id.credit_approval_responsible_id
        approval.activity_schedule(
            "mail.mail_activity_data_todo",
            user_id=responsible.id,
            summary=self.env._("Credit approval: %s", approval.order_id.name),
            note=approval.reason,
        )
        approval.order_id.message_post(
            body=Markup("%s<br/>%s")
            % (
                self.env._(
                    "Credit approval %(name)s requested by %(user)s.",
                    name=approval.name,
                    user=self.env.user.name,
                ),
                approval.reason,
            ),
            subtype_xmlid="mail.mt_note",
        )

    # ------------------------------------------------------------------
    # Decisions
    # ------------------------------------------------------------------

    @api.model
    def _credit_is_risk_manager(self):
        return is_risk_manager(self.env)

    def _check_can_decide(self):
        if not self.env.user.has_group(RISK_MANAGER_GROUP):
            raise AccessError(
                self.env._(
                    "Only Financial Risk Managers can decide on credit approvals.",
                ),
            )
        for approval in self:
            if approval.requested_by_id == self.env.user:
                raise UserError(
                    self.env._(
                        "You cannot decide on your own credit approval request.",
                    ),
                )

    def _check_order_open_for_decision(self):
        """Decide only while the order is still in the state the request was made for."""
        for approval in self:
            order_state = approval.sudo().order_id.state
            allowed = ("sale",) if approval.is_renewal else ("draft", "sent")
            if order_state not in allowed:
                raise UserError(
                    self.env._(
                        "Order %s is no longer waiting for this credit decision.",
                        approval.sudo().order_id.name,
                    ),
                )

    def action_approve(self):
        self._check_can_decide()
        now = fields.Datetime.now()
        for approval in self:
            if approval.state != "pending":
                raise UserError(self.env._("Only pending requests can be approved."))
            approval._check_order_open_for_decision()
            days = approval.company_id.credit_approval_validity_days
            approval.sudo().write(
                {
                    "state": "approved",
                    "decided_by_id": self.env.user.id,
                    "decided_on": now,
                    "valid_until": now + timedelta(days=days),
                },
            )
            approval._close_request_activities(self.env._("Approved"))
            approval._notify_requester(
                self.env._(
                    "Credit approval %(name)s approved by %(user)s, valid until %(date)s "
                    "for up to %(amount)s.",
                    name=approval.name,
                    user=self.env.user.name,
                    date=approval._format_valid_until(),
                    amount=approval.currency_id.format(approval.amount_requested),
                ),
            )
        return True

    def action_reject(self):
        self._check_can_decide()
        now = fields.Datetime.now()
        for approval in self:
            if approval.state != "pending":
                raise UserError(self.env._("Only pending requests can be rejected."))
            approval._check_order_open_for_decision()
            if not (approval.decision_note or "").strip():
                raise UserError(
                    self.env._("Please write a decision note before rejecting."),
                )
            approval.sudo().write(
                {
                    "state": "rejected",
                    "decided_by_id": self.env.user.id,
                    "decided_on": now,
                },
            )
            approval._close_request_activities(self.env._("Rejected"))
            approval._notify_requester(
                self.env._(
                    "Credit approval %(name)s rejected by %(user)s: %(note)s",
                    name=approval.name,
                    user=self.env.user.name,
                    note=approval.decision_note,
                ),
            )
        return True

    def _set_cancelled(self, note):
        for approval in self.sudo():
            approval.write({"state": "cancelled"})
            approval._close_request_activities(note)
            approval.message_post(body=note, subtype_xmlid="mail.mt_note")

    def _mark_used(self, rate):
        """Record use at ``rate`` (order currency -> credit currency, currency rule)."""
        self.sudo().write(
            {"state": "used", "used_on": fields.Datetime.now(), "credit_rate": rate},
        )

    def _close_request_activities(self, feedback):
        self.sudo().activity_ids.action_feedback(feedback=feedback)

    def _format_valid_until(self):
        """The validity end in the requester's time zone, naming the zone: the chatter
        text is stored once and read by people in other zones."""
        self.ensure_one()
        tz = self.requested_by_id.tz or self.env.user.tz or "UTC"
        return "{} ({})".format(
            format_datetime(self.env, self.valid_until, tz=tz, dt_format="short"),
            tz,
        )

    def _notify_requester(self, body):
        self.ensure_one()
        partners = self.requested_by_id.partner_id
        self.sudo().order_id.message_post(
            body=body,
            partner_ids=partners.ids,
            subtype_xmlid="mail.mt_note",
        )

    # ------------------------------------------------------------------
    # Validity
    # ------------------------------------------------------------------

    def _is_bound_to(self, order):
        """An approval only ever applies to its own order, customer and company."""
        self.ensure_one()
        approval = self.sudo()
        return bool(
            approval.order_id == order
            and approval.partner_id == order._credit_partner()
            and approval.company_id == order.company_id,
        )

    def _is_valid_for(self, order, amount, currency, now=None):
        """True when this unused approval can be used for ``order``, now worth ``amount``
        in the credit ``currency`` (currency rule)."""
        self.ensure_one()
        now = now or fields.Datetime.now()
        return bool(
            self.state == "approved"
            and self.valid_until
            and self.valid_until >= now
            and self.currency_id == currency
            and currency.compare_amounts(amount, self.amount_requested) <= 0
            and self._is_bound_to(order),
        )

    def _covers_order(self, order):
        """True when this used approval still covers ``order`` (per-order ceiling).

        The order total is measured at the rate recorded when the approval was used, so a
        later rate movement does not change the exposure of an unchanged order, while added
        lines or quantities do.
        """
        self.ensure_one()
        approval = self.sudo()
        if (
            approval.state != "used"
            or approval.order_currency_id != order.currency_id
            or not approval._is_bound_to(order)
        ):
            return False
        exposure = order.amount_total * approval.credit_rate
        return (
            approval.currency_id.compare_amounts(exposure, approval.amount_requested)
            <= 0
        )
