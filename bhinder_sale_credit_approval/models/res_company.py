from odoo import api, fields, models
from odoo.exceptions import ValidationError


class ResCompany(models.Model):
    _inherit = "res.company"

    credit_approval_responsible_id = fields.Many2one(
        comodel_name="res.users",
        help="Financial Risk Manager who receives a to-do for every credit approval request.",
    )
    credit_approval_validity_days = fields.Integer(
        string="Credit Approval Validity (days)",
        default=7,
        help="Number of days an approved credit request can be used to confirm its order.",
    )

    @api.constrains("credit_approval_validity_days")
    def _check_credit_approval_validity_days(self):
        for company in self:
            if company.credit_approval_validity_days < 1:
                raise ValidationError(
                    self.env._(
                        "The credit approval validity must be at least one day.",
                    ),
                )
