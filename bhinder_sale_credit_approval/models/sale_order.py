from odoo import api, fields, models
from odoo.exceptions import UserError

from .credit_bypass import credit_bypass_grant, is_granted, is_risk_manager

# Maintained by the server only (approval flow); never written by a client.
PROTECTED_ORDER_FIELDS = {
    "credit_approval_id",
    "credit_approval_ids",
    "credit_approval_state",
}
OPEN_APPROVAL_STATES = ("pending", "approved")


class SaleOrder(models.Model):
    _inherit = "sale.order"

    credit_approval_ids = fields.One2many(
        comodel_name="sale.credit.approval",
        inverse_name="order_id",
        string="Credit Approvals",
        readonly=True,
        copy=False,
    )
    credit_approval_id = fields.Many2one(
        comodel_name="sale.credit.approval",
        string="Governing Credit Approval",
        readonly=True,
        copy=False,
        index="btree_not_null",
        help="The used approval (or audited manager override) that the current confirmation "
        "relies on. Its approved amount is the ceiling for later changes.",
    )
    credit_approval_count = fields.Integer(compute="_compute_credit_approval_count")
    credit_approval_state = fields.Selection(
        selection=[
            ("none", "No Request"),
            ("pending", "Credit Pending"),
            ("approved", "Credit Approved"),
            ("rejected", "Credit Rejected"),
            ("used", "Credit Approved (used)"),
            ("cancelled", "Credit Request Cancelled"),
        ],
        string="Credit Approval",
        compute="_compute_credit_approval_state",
        store=True,
        copy=False,
        index=True,
    )
    credit_approval_ready = fields.Boolean(
        compute="_compute_credit_approval_flags",
        help="An approval currently allows confirming this quotation.",
    )
    credit_ceiling_exceeded = fields.Boolean(
        compute="_compute_credit_approval_flags",
        help="The confirmed order grew beyond its approved credit amount.",
    )

    @api.depends("credit_approval_ids")
    def _compute_credit_approval_count(self):
        for order in self:
            order.credit_approval_count = len(order.credit_approval_ids)

    @api.depends("credit_approval_ids.state")
    def _compute_credit_approval_state(self):
        for order in self:
            latest = order.credit_approval_ids.sorted("id")[-1:]
            order.credit_approval_state = latest.state or "none"

    @api.depends(
        "state",
        "amount_total",
        "partner_invoice_id",
        "company_id",
        "credit_approval_id",
        "credit_approval_ids.state",
    )
    def _compute_credit_approval_flags(self):
        for order in self:
            ready = exceeded = False
            if order.id and order.state in ("draft", "sent"):
                ready = bool(order._get_valid_credit_approval()[0])
            elif order.id and order.state == "sale":
                exceeded = bool(order._credit_ceiling_block_message())
            order.credit_approval_ready = ready
            order.credit_ceiling_exceeded = exceeded

    def write(self, vals):
        if not self.env.su and PROTECTED_ORDER_FIELDS & set(vals):
            raise UserError(
                self.env._(
                    "Credit approval links are maintained by the approval flow.",
                ),
            )
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_credit_approval(self):
        """Keep the audit trail; explain instead of failing on the database constraint."""
        if self.sudo().credit_approval_ids:
            raise UserError(
                self.env._(
                    "Orders with credit approval history cannot be deleted. Cancel them "
                    "instead.",
                ),
            )

    # ------------------------------------------------------------------
    # Credit amounts
    # ------------------------------------------------------------------

    def _credit_partner(self):
        """Commercial invoice partner, in the order's company, with access to risk figures."""
        self.ensure_one()
        return self.partner_invoice_id.commercial_partner_id.with_company(
            self.company_id,
        ).sudo()

    def _credit_approval_amount(self, date=None):
        """Return (credit currency, order total in it, rate) on ``date``.

        ``date`` defaults to today: Odoo then uses the latest rate dated strictly before it.
        """
        self.ensure_one()
        currency = self._credit_partner().risk_currency_id
        rate = self.env["res.currency"]._get_conversion_rate(
            self.currency_id,
            currency,
            self.company_id,
            date or fields.Date.context_today(self),
        )
        return currency, self.amount_total * rate, rate

    def _prepare_credit_approval_values(self):
        self.ensure_one()
        partner = self._credit_partner()
        currency, amount, _rate = self._credit_approval_amount()
        return {
            "company_id": self.company_id.id,
            "is_renewal": self.state == "sale",
            "partner_id": partner.id,
            "requested_by_id": self.env.uid,
            "requested_on": fields.Datetime.now(),
            "order_currency_id": self.currency_id.id,
            "order_amount_total": self.amount_total,
            "currency_id": currency.id,
            "amount_requested": currency.round(amount),
            "credit_limit_snapshot": partner.credit_limit,
            "risk_total_snapshot": partner.risk_total,
            "risk_sale_order_snapshot": partner.risk_sale_order,
            "risk_invoice_open_snapshot": partner.risk_invoice_open,
            "risk_invoice_unpaid_snapshot": partner.risk_invoice_unpaid,
            "exception_msg": self.sudo().evaluate_risk_message(partner) or False,
        }

    def _get_valid_credit_approval(self, date=None, now=None, renewal=False):
        """The unused approval that may be used for this order now, if any (currency rule, approval binding)."""
        self.ensure_one()
        currency, amount, rate = self._credit_approval_amount(date)
        approval = self.sudo().credit_approval_ids.filtered(
            lambda a: (
                a.is_renewal == renewal and a._is_valid_for(self, amount, currency, now)
            ),
        )[:1]
        return approval, rate

    def evaluate_risk_message(self, partner):
        """Name the exceeded limits when OCA gives only its generic risk message."""
        message = super().evaluate_risk_message(partner)
        if message and partner.risk_exception:
            details = self._credit_risk_exception_details(partner)
            if details:
                message += "\n".join(details) + "\n"
        return message

    def _credit_risk_exception_details(self, partner):
        """One line per risk limit the partner is over, as OCA's ``risk_exception`` sees it."""
        partner = partner.sudo()
        currency = partner.risk_currency_id
        lines = []
        for field_name, limit_name, _include in partner._risk_field_list():
            value, limit = partner[field_name], partner[limit_name]
            if limit and currency.compare_amounts(value, limit) > 0:
                lines.append(
                    self.env._(
                        "%(risk)s: %(amount)s (limit %(limit)s)",
                        risk=partner._fields[field_name]._description_string(self.env),
                        amount=currency.format(value),
                        limit=currency.format(limit),
                    ),
                )
        credit_limit = partner.credit_limit
        if (
            credit_limit
            and currency.compare_amounts(partner.risk_total, credit_limit) > 0
        ):
            lines.append(
                self.env._(
                    "Total risk: %(amount)s (credit limit %(limit)s)",
                    amount=currency.format(partner.risk_total),
                    limit=currency.format(credit_limit),
                ),
            )
        return lines

    def _credit_risk_block_message(self):
        """The message OCA's confirmation check would block this order with, if any."""
        self.ensure_one()
        order = self.sudo()
        if order.company_id.allow_overrisk_sale_confirmation:
            return ""
        return order.evaluate_risk_message(
            order.partner_invoice_id.commercial_partner_id,
        )

    # ------------------------------------------------------------------
    # Delivery ceiling (per-order)
    # ------------------------------------------------------------------

    def _credit_needs_renewal(self):
        """A confirmed order whose total grew beyond its governing approval."""
        self.ensure_one()
        order = self.sudo()
        governing = order.credit_approval_id
        return bool(
            order.state == "sale" and governing and not governing._covers_order(order),
        )

    def _credit_ceiling_block_message(self):
        """Per-order hard ceiling: why this order's stock steps are held, or "" if they are not.

        Independent of OCA's customer-level risk: an order above its governing approval stays
        held even when the customer is back under its credit limit, until an approved,
        unexpired renewal covers it. The governing approval's amount is never changed.
        """
        self.ensure_one()
        order = self.sudo()
        if not order._credit_needs_renewal():
            return ""
        if order._get_valid_credit_approval(renewal=True)[0]:
            return ""
        governing = order.credit_approval_id
        currency = governing.currency_id
        return self.env._(
            "%(order)s exceeds its approved credit amount (%(approved)s, approval "
            "%(approval)s; the order is now worth %(exposure)s). Its transfers are on hold "
            "until Credit Control approves a renewal: use Request Credit Renewal on the order.",
            order=order.name,
            approved=currency.format(governing.amount_requested),
            approval=governing.name,
            exposure=currency.format(order.amount_total * governing.credit_rate),
        )

    def _credit_delivery_approval(self):
        """Return (approval, rate) covering this order's stock operations now, if any.

        The governing approval covers while the order stays within its amount; otherwise an
        approved, unexpired renewal that covers the order at today's rate takes over.
        """
        self.ensure_one()
        order = self.sudo()
        none = order.env["sale.credit.approval"]
        if order.state != "sale":
            return none, 0.0
        governing = order.credit_approval_id
        if governing and governing._covers_order(order):
            return governing, governing.credit_rate
        if not governing:
            return none, 0.0
        return order._get_valid_credit_approval(renewal=True)

    def _credit_use_renewal(self, approval, rate):
        self.ensure_one()
        approval._mark_used(rate)
        self.sudo().write({"credit_approval_id": approval.id})
        self.sudo().message_post(
            body=self.env._(
                "Renewed credit approval %(name)s (approved by %(user)s) now covers this "
                "order up to %(amount)s.",
                name=approval.name,
                user=approval.decided_by_id.name,
                amount=approval.currency_id.format(approval.amount_requested),
            ),
            subtype_xmlid="mail.mt_note",
        )

    # ------------------------------------------------------------------
    # Confirmation
    # ------------------------------------------------------------------

    def action_confirm(self):
        orders = self
        manager_override = False
        if self.env.context.get("bypass_risk"):
            if is_granted(set(self.ids)):
                # Trusted server-side bypass (e.g. an online payment).
                res = super().action_confirm()
                self._credit_after_confirm_without_approval(
                    self.env._("Order confirmed by a trusted server process."),
                )
                return res
            # Never trust a client-supplied bypass. A Financial Risk Manager may
            # override, and the override is audited below.
            manager_override = is_risk_manager(self.env)
            orders = self.with_context(bypass_risk=False)
        today = fields.Date.context_today(self)
        now = fields.Datetime.now()
        approved_orders = orders.browse()
        uses = []
        for order in orders:
            approval, rate = order._get_valid_credit_approval(today, now)
            if approval:
                approved_orders |= order
                uses.append((order, approval, rate))
        others = orders - approved_orders
        res = True
        if others:
            if manager_override:
                # Compute the risk messages before confirming changes the risk.
                messages = {o: o._credit_risk_block_message() for o in others}
                with credit_bypass_grant(others.ids):
                    res = super(
                        SaleOrder,
                        others.with_context(bypass_risk=True),
                    ).action_confirm()
                others._credit_record_manager_override(messages)
            else:
                # OCA's check runs here and may return its "risk exceeded" wizard.
                res = super(SaleOrder, others).action_confirm()
                if isinstance(res, dict):
                    return res
                others._credit_after_confirm_without_approval(
                    self.env._("Order confirmed without using a credit approval."),
                )
        if approved_orders:
            with credit_bypass_grant(approved_orders.ids):
                super(
                    SaleOrder,
                    approved_orders.with_context(bypass_risk=True),
                ).action_confirm()
            for order, approval, rate in uses:
                approval._mark_used(rate)
                order.sudo().write({"credit_approval_id": approval.id})
                order.message_post(
                    body=self.env._(
                        "Confirmed under credit approval %(name)s (approved by %(user)s).",
                        name=approval.name,
                        user=approval.decided_by_id.name,
                    ),
                    subtype_xmlid="mail.mt_note",
                )
        return res

    def _credit_record_manager_override(self, messages):
        """Audit a Financial Risk Manager override.

        The audit is built from server data only: the acting user and the risk message the
        server computed before confirming. Nothing is taken from the client or the wizard.
        """
        Approval = (
            self.env["sale.credit.approval"]
            .sudo()
            .with_context(credit_approval_internal=True)
        )
        now = fields.Datetime.now()
        today = fields.Date.context_today(self)
        for order in self:
            if not messages[order]:
                order._credit_after_confirm_without_approval(
                    self.env._("Order confirmed without using a credit approval."),
                )
                continue
            _currency, _amount, rate = order._credit_approval_amount(today)
            audit = Approval.create(
                {
                    "order_id": order.id,
                    "reason": self.env._(
                        "Direct override from the risk-exceeded warning.",
                    ),
                    "is_renewal": False,
                    "requested_by_id": self.env.uid,
                    "requested_on": now,
                    "exception_msg": messages[order],
                    "state": "used",
                    "decided_by_id": self.env.uid,
                    "decided_on": now,
                    "valid_until": now,
                    "used_on": now,
                    "credit_rate": rate,
                    "decision_note": self.env._(
                        "Confirmed by %s (Financial Risk Manager) with 'Continue'.",
                        self.env.user.name,
                    ),
                },
            )
            order._credit_cancel_open_requests(
                self.env._("Superseded by manager override %s.", audit.name),
            )
            order.sudo().write({"credit_approval_id": audit.id})

    def _credit_after_confirm_without_approval(self, note):
        for order in self.filtered(lambda o: o.state == "sale"):
            order._credit_cancel_open_requests(note)
            if order.sudo().credit_approval_id:
                order.sudo().write({"credit_approval_id": False})

    def _credit_cancel_open_requests(self, note):
        """Close pending requests and unused approvals, with their activities."""
        open_requests = self.sudo().credit_approval_ids.filtered(
            lambda a: a.state in OPEN_APPROVAL_STATES,
        )
        if open_requests:
            open_requests._set_cancelled(note)

    def _action_cancel(self):
        res = super()._action_cancel()
        for order in self:
            order._credit_cancel_open_requests(
                self.env._("Order %s was cancelled.", order.name),
            )
        # A cancelled order no longer relies on any approval; after a reset to quotation it
        # needs a new one.
        governed = self.sudo().filtered("credit_approval_id")
        if governed:
            governed.write({"credit_approval_id": False})
        return res

    def action_request_credit_renewal(self):
        """Open OCA's risk warning for a confirmed order over its approved amount, so
        the salesperson can request a renewed approval. It has no operation to continue."""
        self.ensure_one()
        if not self._credit_needs_renewal():
            raise UserError(
                self.env._("This order is within its approved credit amount."),
            )
        governing = self.sudo().credit_approval_id
        wizard = self.env["partner.risk.exceeded.wiz"].create(
            {
                "exception_msg": self.env._(
                    "Order %(order)s now exceeds its approved credit amount of %(amount)s. "
                    "Further deliveries are on hold until a renewed approval.",
                    order=self.name,
                    amount=governing.currency_id.format(governing.amount_requested),
                ),
                "partner_id": self._credit_partner().id,
                "origin_reference": f"{self._name},{self.id}",
                "continue_method": False,
            },
        )
        return wizard.action_show()

    def action_view_credit_approvals(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "bhinder_sale_credit_approval.action_sale_credit_approval",
        )
        action["domain"] = [("order_id", "=", self.id)]
        action["context"] = {"create": False}
        return action
