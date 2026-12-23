from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    invoice_group_by_delivery = fields.Boolean(
        related="company_id.invoice_group_by_delivery",
        readonly=False,
    )
