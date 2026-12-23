from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

REPORT = "account.report_invoice"


@tagged("post_install", "-at_install")
class InvoiceByDeliveryCommon(AccountTestInvoicingCommon):
    """Deterministic fixtures: own customer and products, no demo data, no taxes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.write(
            {
                "group_ids": [
                    Command.link(cls.env.ref("sales_team.group_sale_manager").id),
                    Command.link(cls.env.ref("stock.group_stock_manager").id),
                ],
            },
        )
        cls.company = cls.env.company
        cls.company.invoice_group_by_delivery = True
        cls.customer = cls.env["res.partner"].create(
            {"name": "IBD Customer", "email": "ibd@example.com"},
        )
        cls.desk = cls._ibd_product("IBD Desk", 450.0)
        cls.chair = cls._ibd_product("IBD Chair", 120.0)
        cls.service = cls._ibd_product("IBD Setup Service", 90.0, ptype="service")

    @classmethod
    def _ibd_product(cls, name, price, ptype="consu"):
        return cls.env["product.product"].create(
            {
                "name": name,
                "type": ptype,
                "list_price": price,
                "invoice_policy": "delivery" if ptype == "consu" else "order",
                "taxes_id": [Command.clear()],
            },
        )

    def _order(self, lines):
        """``lines``: list of (product, qty). Returns a confirmed order."""
        order = self.env["sale.order"].create(
            {
                "partner_id": self.customer.id,
                "order_line": [
                    Command.create(
                        {
                            "product_id": product.id,
                            "product_uom_qty": qty,
                            "price_unit": product.list_price,
                            "tax_ids": [Command.clear()],
                        },
                    )
                    for product, qty in lines
                ],
            },
        )
        order.action_confirm()
        return order

    def _deliver(self, order, quantities, backorder=True):
        """Validate the open picking of ``order`` with ``{product: qty}`` done quantities.
        Returns the validated picking."""
        picking = order.picking_ids.filtered(
            lambda p: p.state not in ("done", "cancel"),
        )
        picking = picking.sorted("id")[:1]
        for move in picking.move_ids:
            move.quantity = quantities.get(move.product_id, 0.0)
            move.picked = True
        picking.with_context(
            skip_backorder=True,
            picking_ids_not_to_backorder=[] if backorder else picking.ids,
        ).button_validate()
        self.assertEqual(picking.state, "done")
        return picking

    def _invoice(self, order, post=True):
        invoice = order._create_invoices(final=True)
        if post:
            invoice.action_post()
        return invoice

    def _report_html(self, move):
        html, _kind = self.env["ir.actions.report"]._render_qweb_html(REPORT, move.ids)
        return html.decode() if isinstance(html, bytes) else html

    def _return(self, picking, quantities):
        """Return ``{product: qty}`` of a done picking, marked "to refund"."""
        return_picking = picking._create_return()
        for move in return_picking.move_ids:
            if move.product_id in quantities:
                move.product_uom_qty = quantities[move.product_id]
                move.to_refund = True
                move.quantity = quantities[move.product_id]
                move.picked = True
            else:
                move.unlink()
        return_picking.button_validate()
        self.assertEqual(return_picking.state, "done")
        return return_picking
