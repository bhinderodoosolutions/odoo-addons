from datetime import timedelta

from odoo.tests import tagged

from .common import CreditApprovalCommon


@tagged("post_install", "-at_install", "bhinder_sale_credit_approval")
class TestCreditApprovalCurrency(CreditApprovalCommon):
    """Currency rule: the approved amount is in the credit currency; at confirmation the
    order is re-converted with the confirmation-date rate (latest rate before today)."""

    def test_01_foreign_order_converted_into_credit_currency(self):
        # 3000 foreign / 2.0 = 1500 in the company (credit) currency > 1000 limit.
        order = self._create_order(3000.0, currency=self.foreign_currency)
        approval = self._request(order)
        self.assertEqual(approval.order_currency_id, self.foreign_currency)
        self.assertAlmostEqual(approval.order_amount_total, 3000.0)
        self.assertEqual(approval.currency_id, self.main_currency)
        self.assertAlmostEqual(approval.amount_requested, 1500.0)

    def test_02_conversion_decides_the_limit(self):
        # 1800 foreign would exceed 1000 raw, but is 900 once converted.
        order = self._create_order(1800.0, currency=self.foreign_currency)
        self.assertIs(self._confirm(order), True)

    def test_03_adverse_rate_change_blocks_until_new_approval(self):
        order = self._create_order(3000.0, currency=self.foreign_currency)
        approval = self._approve(self._request(order))
        # Foreign currency strengthens: 3000 / 1.5 = 2000 > 1500 approved.
        self._set_rate(self.foreign_currency, 1.5, self.today - timedelta(days=1))
        self.assertBlocked(self._confirm(order), order)
        self.assertEqual(approval.state, "approved")
        renewed = self._request(order, reason="Rate moved, customer still good")
        self.assertEqual(approval.state, "cancelled")
        self.assertAlmostEqual(renewed.amount_requested, 2000.0)

    def test_04_favourable_rate_change_stays_within_approval(self):
        order = self._create_order(3000.0, currency=self.foreign_currency)
        approval = self._approve(self._request(order))
        # 3000 / 2.5 = 1200 <= 1500 approved.
        self._set_rate(self.foreign_currency, 2.5, self.today - timedelta(days=1))
        self.assertIs(self._confirm(order), True)
        self.assertEqual(approval.state, "used")

    def test_05_rate_dated_today_is_not_used_today(self):
        # Odoo 20: a rate dated today applies from tomorrow, so today's 1.0 is ignored.
        order = self._create_order(3000.0, currency=self.foreign_currency)
        approval = self._approve(self._request(order))
        self._set_rate(self.foreign_currency, 1.0, self.today)
        self.assertIs(self._confirm(order), True)
        self.assertEqual(approval.state, "used")

    def test_06_manual_credit_currency(self):
        self.partner.with_company(self.company).write(
            {
                "credit_currency": "manual",
                "manual_credit_currency_id": self.foreign_currency.id,
                "credit_limit": 2000.0,
            },
        )
        # 1500 company currency = 3000 foreign > 2000 foreign limit.
        order = self._create_order(1500.0)
        approval = self._request(order)
        self.assertEqual(approval.currency_id, self.foreign_currency)
        self.assertAlmostEqual(approval.amount_requested, 3000.0)
        self._approve(approval)
        self.assertIs(self._confirm(order), True)

    def test_07_changed_credit_currency_invalidates_approval(self):
        order = self._create_order(1500.0)
        approval = self._approve(self._request(order))
        self.partner.with_company(self.company).write(
            {
                "credit_currency": "manual",
                "manual_credit_currency_id": self.foreign_currency.id,
            },
        )
        self.assertBlocked(self._confirm(order), order)
        self.assertEqual(approval.state, "approved")
