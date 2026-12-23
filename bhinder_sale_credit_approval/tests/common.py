from datetime import timedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.service.model import call_kw
from odoo.tests import TransactionCase, new_test_user

from odoo.addons.base.tests.common import DISABLED_MAIL_CREATE_CONTEXT

RISK_MANAGER = "account_financial_risk.group_account_financial_risk_manager"
WIZARD_MODEL = "partner.risk.exceeded.wiz"
CEILING_MESSAGE = "exceeds its approved credit amount"


class CreditApprovalCommon(TransactionCase):
    """Deterministic fixtures: explicit rates dated before today, no reliance on demo data.

    Odoo 20 converts with the latest rate dated strictly before the conversion date, so every
    rate below is dated in the past. Credit limit 1000 in the company currency.
    Foreign rate 2.0 (2 foreign units = 1 company unit).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, **DISABLED_MAIL_CREATE_CONTEXT))
        cls.company = cls.env.company
        cls.main_currency = cls.company.currency_id
        eur, usd = cls.env.ref("base.EUR"), cls.env.ref("base.USD")
        cls.foreign_currency = eur if cls.main_currency != eur else usd
        cls.foreign_currency.active = True
        cls.today = fields.Date.today()
        cls.rate_date = cls.today - timedelta(days=10)
        cls._set_rate(cls.main_currency, 1.0, cls.rate_date)
        cls._set_rate(cls.foreign_currency, 2.0, cls.rate_date)

        cls.salesman = new_test_user(
            cls.env,
            login="cra_sales",
            groups="base.group_user,sales_team.group_sale_salesman",
        )
        cls.salesman2 = new_test_user(
            cls.env,
            login="cra_sales2",
            groups="base.group_user,sales_team.group_sale_salesman",
        )
        manager_groups = (
            f"base.group_user,sales_team.group_sale_salesman_all_leads,{RISK_MANAGER}"
        )
        cls.controller = new_test_user(
            cls.env,
            login="cra_credit",
            groups=manager_groups,
        )
        cls.controller2 = new_test_user(
            cls.env,
            login="cra_credit2",
            groups=manager_groups,
        )
        cls.stock_user = new_test_user(
            cls.env,
            login="cra_stock",
            groups="base.group_user,stock.group_stock_user",
        )

        cls.company.write(
            {
                "credit_approval_responsible_id": cls.controller.id,
                "credit_approval_validity_days": 7,
                "allow_overrisk_sale_confirmation": False,
            },
        )
        cls.partner = cls.env["res.partner"].create(
            {"name": "CRA Customer", "customer_rank": 1},
        )
        cls.partner.with_company(cls.company).write(
            {"credit_limit": 1000.0, "risk_sale_order_include": True},
        )
        cls.product = cls.env["product.product"].create(
            {
                "name": "CRA Product",
                "type": "consu",
                "list_price": 100.0,
                "taxes_id": [Command.clear()],
            },
        )
        cls.other_partner = cls.env["res.partner"].create(
            {"name": "CRA Other Customer", "customer_rank": 1},
        )
        cls.other_partner.with_company(cls.company).write(
            {"credit_limit": 1000.0, "risk_sale_order_include": True},
        )
        cls.warehouse = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)],
            limit=1,
        )
        cls.pricelist_main = cls.env["product.pricelist"].create(
            {"name": "CRA main", "currency_id": cls.main_currency.id},
        )
        cls.pricelist_foreign = cls.env["product.pricelist"].create(
            {"name": "CRA foreign", "currency_id": cls.foreign_currency.id},
        )

    @classmethod
    def _set_rate(cls, currency, rate, date):
        return cls.env["res.currency.rate"].create(
            {
                "currency_id": currency.id,
                "rate": rate,
                "name": date,
                "company_id": cls.company.id,
            },
        )

    def _create_order(
        self,
        amount,
        user=None,
        currency=None,
        qty=1.0,
        partner=None,
        product=None,
    ):
        user = user or self.salesman
        pricelist = (
            self.pricelist_foreign
            if currency == self.foreign_currency
            else self.pricelist_main
        )
        return (
            self.env["sale.order"]
            .with_user(user)
            .create(
                {
                    "partner_id": (partner or self.partner).id,
                    "pricelist_id": pricelist.id,
                    "user_id": user.id,
                    "order_line": [
                        Command.create(
                            {
                                "product_id": (product or self.product).id,
                                "product_uom_qty": qty,
                                "price_unit": amount / qty,
                                "tax_ids": [Command.clear()],
                            },
                        ),
                    ],
                },
            )
        )

    def _confirm(self, order, user=None):
        return order.with_user(user or self.salesman).action_confirm()

    def assertBlocked(self, result, order):
        self.assertIsInstance(
            result,
            dict,
            "Confirmation should return the risk wizard",
        )
        self.assertEqual(result.get("res_model"), WIZARD_MODEL)
        self.assertIn(order.state, ("draft", "sent"))

    def _request(
        self,
        order,
        reason="Long-standing customer, payment promised",
        user=None,
    ):
        user = user or self.salesman
        result = self._confirm(order, user)
        self.assertBlocked(result, order)
        wizard = self.env[WIZARD_MODEL].with_user(user).browse(result["res_id"])
        wizard.credit_approval_reason = reason
        wizard.action_request_credit_approval()
        return order.sudo().credit_approval_ids.sorted("id")[-1:]

    def _approve(self, approval, user=None):
        approval.with_user(user or self.controller).action_approve()
        return approval

    def _rpc(self, user, records, method, context):
        """Call ``method`` the way an RPC client does (``odoo.service.model.call_kw``):
        the client chooses the whole context."""
        return call_kw(
            self.env[records._name].with_user(user),
            method,
            [records.ids],
            {"context": context},
        )

    def _add_line(self, order, amount, qty=1.0, user=None):
        order.with_user(user or self.salesman).write(
            {
                "order_line": [
                    Command.create(
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": qty,
                            "price_unit": amount / qty,
                            "tax_ids": [Command.clear()],
                        },
                    ),
                ],
            },
        )

    def _set_line(self, line, qty, price_unit, user=None):
        # Changing the quantity re-applies the pricelist price: set both.
        line.with_user(user or self.salesman).write(
            {"product_uom_qty": qty, "price_unit": price_unit},
        )

    def _approved_confirmed(
        self,
        requested,
        confirmed=None,
        currency=None,
        qty=1.0,
        product=None,
    ):
        """An order approved for ``requested`` and confirmed at ``confirmed`` (<= requested),
        leaving headroom under the approved amount."""
        order = self._create_order(
            requested,
            currency=currency,
            qty=qty,
            product=product,
        )
        approval = self._approve(self._request(order))
        if confirmed is not None:
            line = order.order_line
            self._set_line(line, qty, confirmed / qty)
        self.assertIs(self._confirm(order), True)
        self.assertEqual(order.sudo().credit_approval_id, approval)
        return order, approval

    def _open_pickings(self, order):
        return order.sudo().picking_ids.filtered(
            lambda p: p.state not in ("done", "cancel"),
        )

    def _validate(self, pickings, user=None, qty=None):
        pickings = pickings.with_user(user or self.stock_user)
        for move in pickings.move_ids:
            move.quantity = qty if qty is not None else move.product_uom_qty
            move.picked = True
        return pickings.button_validate()

    def assertRiskWizard(self, result):
        self.assertIsInstance(result, dict, "Expected OCA's risk wizard")
        self.assertEqual(result.get("res_model"), WIZARD_MODEL)

    def assertHeld(self, order, user=None):
        """Per-order ceiling: the order's transfers cannot be reserved or validated."""
        pickings = self._open_pickings(order)
        self.assertTrue(pickings)
        order.invalidate_recordset(["credit_ceiling_exceeded", "credit_approval_ready"])
        self.assertTrue(order.credit_ceiling_exceeded)
        user = user or self.stock_user
        with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
            self._validate(pickings, user=user)
        with self.assertRaisesRegex(UserError, CEILING_MESSAGE):
            pickings.with_user(user).action_assign()
        self.assertTrue(all(p.state != "done" for p in pickings))
