from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    invoice_group_by_delivery = fields.Boolean(
        string="Group invoice lines by delivery",
        help="Print customer invoices and credit notes with one section per delivery order.",
    )
