from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    credit_approval_responsible_id = fields.Many2one(
        related="company_id.credit_approval_responsible_id",
        readonly=False,
    )
    credit_approval_validity_days = fields.Integer(
        related="company_id.credit_approval_validity_days",
        readonly=False,
    )
