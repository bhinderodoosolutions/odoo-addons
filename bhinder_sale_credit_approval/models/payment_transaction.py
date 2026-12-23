from odoo import models

from .credit_bypass import credit_bypass_grant


class PaymentTransaction(models.Model):
    _inherit = "payment.transaction"

    # OCA's sale_financial_risk confirms paid orders with ``bypass_risk=True`` from these
    # server-only methods (private: not callable over RPC). Grant that bypass for the
    # transaction's own orders so the addon's bypass guard keeps OCA's payment flow working.

    def _credit_granted_order_ids(self):
        return self.sudo().sale_order_ids.ids

    def _set_authorized(self, **kwargs):
        with credit_bypass_grant(self._credit_granted_order_ids()):
            return super()._set_authorized(**kwargs)

    def _post_process(self):
        with credit_bypass_grant(self._credit_granted_order_ids()):
            return super()._post_process()
