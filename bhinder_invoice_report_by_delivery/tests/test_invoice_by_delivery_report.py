import re

from odoo.tests import tagged

from .common import InvoiceByDeliveryCommon

HEADING = "o_delivery_group_heading"


def _normalise(html):
    return re.sub(r"\s+", " ", html)


@tagged("post_install", "-at_install")
class TestInvoiceByDeliveryReport(InvoiceByDeliveryCommon):
    """The rendered invoice (``_render_qweb_html`` of ``account.report_invoice``)."""

    def _headings(self, html):
        return re.findall(
            r'class="o_delivery_group_heading[^"]*".*?<td[^>]*>(.*?)</td>',
            html,
            flags=re.S,
        )

    def test_off_equals_standard_layout(self):
        order = self._order([(self.desk, 2), (self.service, 1)])
        self._deliver(order, {self.desk: 2})
        invoice = self._invoice(order)
        self.company.invoice_group_by_delivery = False
        html_off = self._report_html(invoice)
        self.assertNotIn(HEADING, html_off)
        self.assertNotIn("Several deliveries", html_off)
        # Disable this addon's template: the standard report must render identically.
        view = self.env.ref(
            "bhinder_invoice_report_by_delivery.report_invoice_document",
        )
        view.active = False
        html_standard = self._report_html(invoice)
        self.assertEqual(_normalise(html_off), _normalise(html_standard))

    def test_one_picking_rendered(self):
        order = self._order([(self.desk, 2), (self.chair, 3)])
        picking = self._deliver(order, {self.desk: 2, self.chair: 3})
        html = self._report_html(self._invoice(order))
        headings = self._headings(html)
        self.assertEqual(len(headings), 1)
        self.assertIn(picking.name, headings[0])
        self.assertLess(html.index(picking.name), html.index("IBD Desk"))
        self.assertNotIn("Other lines", html)
        self.assertNotIn("Several deliveries", html)

    def test_two_invoices_rendered(self):
        order = self._order([(self.desk, 6)])
        picking_1 = self._deliver(order, {self.desk: 4})
        invoice_1 = self._invoice(order)
        picking_2 = self._deliver(order, {self.desk: 2})
        invoice_2 = self._invoice(order)
        html_1, html_2 = self._report_html(invoice_1), self._report_html(invoice_2)
        self.assertIn(picking_1.name, self._headings(html_1)[0])
        self.assertIn(picking_2.name, self._headings(html_2)[0])
        self.assertNotIn(picking_2.name, html_1)
        self.assertNotIn(picking_1.name, html_2)

    def test_several_and_other_rendered(self):
        order = self._order([(self.desk, 6), (self.chair, 4), (self.service, 1)])
        picking_1 = self._deliver(order, {self.desk: 4, self.chair: 4})
        picking_2 = self._deliver(order, {self.desk: 2})
        invoice = self._invoice(order)
        html = self._report_html(invoice)
        headings = self._headings(html)
        self.assertEqual(len(headings), 3)
        self.assertIn(picking_1.name, headings[0])
        self.assertIn("Several deliveries", headings[1])
        self.assertIn("Other lines", headings[2])
        # Per-picking quantities under the desk line.
        detail = re.search(r"o_delivery_detail.*?</tr>", html, flags=re.S).group(0)
        text = re.sub(r"<[^>]+>", " ", detail)
        text = re.sub(r"\s+", " ", text)
        self.assertIn(picking_1.name, text)
        self.assertIn(picking_2.name, text)
        self.assertRegex(text, r"4\.00")
        self.assertRegex(text, r"2\.00")
        # Order of sections on the page.
        positions = [
            html.index(m) for m in ("IBD Chair", "IBD Desk", "IBD Setup Service")
        ]
        self.assertEqual(positions, sorted(positions))
        # Totals are the standard ones.
        self.assertIn("3,270.00", html)

    def test_credit_note_rendered(self):
        order = self._order([(self.desk, 5)])
        picking = self._deliver(order, {self.desk: 5})
        self._invoice(order)
        return_picking = self._return(picking, {self.desk: 2})
        credit_note = order._create_invoices(final=True)
        credit_note.action_post()
        html = self._report_html(credit_note)
        self.assertIn(return_picking.name, self._headings(html)[0])
        self.assertIn("Credit Note", html)

    def test_vendor_bill_has_no_headings(self):
        bill = self.init_invoice("in_invoice", products=[self.chair], post=True)
        self.assertNotIn(HEADING, self._report_html(bill))
