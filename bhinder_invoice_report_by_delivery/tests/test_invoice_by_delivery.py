from odoo import Command
from odoo.tests import tagged

from .common import InvoiceByDeliveryCommon


@tagged("post_install", "-at_install")
class TestInvoiceByDelivery(InvoiceByDeliveryCommon):
    """The grouping data returned by ``account.move._get_delivery_report``."""

    def _heading_kinds(self, move):
        data = move._get_delivery_report()
        return [
            (
                line,
                data["headings"][line.id]["kind"],
                data["headings"][line.id]["picking"],
            )
            for line in data["lines"]
            if line.id in data["headings"]
        ]

    def test_setting_off_returns_nothing(self):
        self.company.invoice_group_by_delivery = False
        order = self._order([(self.desk, 2)])
        picking = self._deliver(order, {self.desk: 2})
        invoice = self._invoice(order)
        self.assertEqual(invoice.invoice_line_ids.move_line_ids.picking_id, picking)
        self.assertIsNone(invoice._get_delivery_report())

    def test_setting_default_is_off(self):
        company = self.env["res.company"].create({"name": "IBD New Company"})
        self.assertFalse(company.invoice_group_by_delivery)

    def test_one_picking(self):
        order = self._order([(self.desk, 2), (self.chair, 3)])
        picking = self._deliver(order, {self.desk: 2, self.chair: 3})
        invoice = self._invoice(order)
        data = invoice._get_delivery_report()
        self.assertEqual(data["lines"], invoice._get_move_lines_to_report())
        headings = self._heading_kinds(invoice)
        self.assertEqual(len(headings), 1)
        self.assertEqual(headings[0][1:], ("single", picking))
        self.assertFalse(data["details"])

    def test_two_pickings_two_invoices(self):
        order = self._order([(self.desk, 6)])
        picking_1 = self._deliver(order, {self.desk: 4})
        invoice_1 = self._invoice(order)
        picking_2 = self._deliver(order, {self.desk: 2})
        invoice_2 = self._invoice(order)
        self.assertNotEqual(picking_1, picking_2)
        self.assertEqual(self._heading_kinds(invoice_1)[0][1:], ("single", picking_1))
        self.assertEqual(self._heading_kinds(invoice_2)[0][1:], ("single", picking_2))
        self.assertEqual(invoice_1.invoice_line_ids.quantity, 4)
        self.assertEqual(invoice_2.invoice_line_ids.quantity, 2)

    def test_one_invoice_two_deliveries(self):
        order = self._order([(self.desk, 6), (self.chair, 4)])
        picking_1 = self._deliver(order, {self.desk: 4, self.chair: 4})
        picking_2 = self._deliver(order, {self.desk: 2})
        invoice = self._invoice(order)
        data = invoice._get_delivery_report()
        desk_line = invoice.invoice_line_ids.filtered(
            lambda line: line.product_id == self.desk,
        )
        chair_line = invoice.invoice_line_ids.filtered(
            lambda line: line.product_id == self.chair,
        )
        self.assertEqual(
            [(line, kind) for line, kind, _p in self._heading_kinds(invoice)],
            [(chair_line, "single"), (desk_line, "several")],
        )
        self.assertEqual(
            data["details"][desk_line.id],
            [(picking_1, 4.0), (picking_2, 2.0)],
        )
        self.assertNotIn(chair_line.id, data["details"])
        self.assertEqual(desk_line.quantity, 6)

    def test_service_goes_to_other_lines(self):
        order = self._order([(self.desk, 1), (self.service, 1)])
        self._deliver(order, {self.desk: 1})
        invoice = self._invoice(order)
        kinds = [kind for _line, kind, _p in self._heading_kinds(invoice)]
        self.assertEqual(kinds, ["single", "other"])
        data = invoice._get_delivery_report()
        self.assertEqual(data["lines"][-1].product_id, self.service)

    def test_line_without_sale_link(self):
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer.id,
                "invoice_date": "2026-01-15",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.chair.id,
                            "quantity": 1,
                            "price_unit": 120.0,
                        },
                    ),
                ],
            },
        )
        invoice.action_post()
        self.assertEqual(
            [kind for _line, kind, _p in self._heading_kinds(invoice)],
            ["other"],
        )

    def test_totals_unchanged(self):
        order = self._order([(self.desk, 6), (self.chair, 4), (self.service, 1)])
        self._deliver(order, {self.desk: 4, self.chair: 4})
        self._deliver(order, {self.desk: 2})
        invoice = self._invoice(order)
        data = invoice._get_delivery_report()
        self.assertEqual(
            set(data["lines"].ids),
            set(invoice._get_move_lines_to_report().ids),
        )
        self.assertEqual(
            sum(data["lines"].mapped("price_subtotal")),
            invoice.amount_untaxed,
        )
        self.assertEqual(invoice.amount_total, 6 * 450 + 4 * 120 + 90)

    def test_user_sections_and_notes(self):
        order = self._order([(self.desk, 6), (self.chair, 4)])
        self._deliver(order, {self.desk: 4, self.chair: 4})
        self._deliver(order, {self.desk: 2})
        invoice = self._invoice(order, post=False)
        desk_line = invoice.invoice_line_ids.filtered(
            lambda line: line.product_id == self.desk,
        )
        chair_line = invoice.invoice_line_ids.filtered(
            lambda line: line.product_id == self.chair,
        )
        invoice.write(
            {
                "invoice_line_ids": [
                    Command.create(
                        {
                            "display_type": "line_section",
                            "name": "Furniture",
                            "sequence": 1,
                        },
                    ),
                    Command.create(
                        {
                            "display_type": "line_note",
                            "name": "Leading note",
                            "sequence": 2,
                        },
                    ),
                ],
            },
        )
        section = invoice.invoice_line_ids.filtered(
            lambda line: line.display_type == "line_section",
        )
        note = invoice.invoice_line_ids.filtered(
            lambda line: line.name == "Leading note",
        )
        desk_line.sequence = 11
        chair_line.sequence = 12
        # Note typed right after the desk line.
        after = self.env["account.move.line"].create(
            {
                "move_id": invoice.id,
                "display_type": "line_note",
                "name": "After desk",
                "sequence": 11,
            },
        )
        invoice.invalidate_recordset()
        data = invoice._get_delivery_report()
        lines = data["lines"]
        self.assertEqual(lines[0], section)
        self.assertEqual(lines[1], note)
        # Chair (single, picking 1) sorts before the desk (several); the note stays with the desk.
        self.assertEqual(lines[2], chair_line)
        self.assertEqual(lines[3], desk_line)
        self.assertEqual(lines[4], after)
        self.assertEqual(set(lines.ids), set(invoice._get_move_lines_to_report().ids))

    def test_vendor_bill_unaffected(self):
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.customer.id,
                "invoice_date": "2026-01-15",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.chair.id,
                            "quantity": 1,
                            "price_unit": 50.0,
                        },
                    ),
                ],
            },
        )
        self.assertIsNone(bill._get_delivery_report())

    def test_credit_note_from_return(self):
        order = self._order([(self.desk, 5)])
        picking = self._deliver(order, {self.desk: 5})
        invoice = self._invoice(order)
        return_picking = self._return(picking, {self.desk: 2})
        credit_note = order._create_invoices(final=True)
        self.assertEqual(credit_note.move_type, "out_refund")
        credit_note.action_post()
        self.assertEqual(
            credit_note.invoice_line_ids.move_line_ids.picking_id,
            return_picking,
        )
        headings = self._heading_kinds(credit_note)
        self.assertEqual(headings[0][1:], ("single", return_picking))
        self.assertEqual(self._heading_kinds(invoice)[0][1:], ("single", picking))

    def test_setting_is_per_company(self):
        other = self.env["res.company"].create({"name": "IBD Other Company"})
        order = self._order([(self.desk, 1)])
        self._deliver(order, {self.desk: 1})
        invoice = self._invoice(order)
        self.assertIsNotNone(invoice._get_delivery_report())
        other.invoice_group_by_delivery = False
        self.company.invoice_group_by_delivery = False
        self.assertIsNone(invoice._get_delivery_report())
