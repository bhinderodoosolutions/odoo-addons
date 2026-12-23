{
    "name": "Sale Credit Hold Approval",
    "summary": "Request, approve and audit credit-limit overrides on sales orders "
    "(on top of OCA Financial Risk)",
    "author": "Bhinder Odoo Solutions",
    "category": "Sales/Sales",
    "version": "1.0.0",
    "website": "https://github.com/bhinderodoosolutions/odoo-addons",
    "license": "AGPL-3",
    "depends": [
        "mail",
        "sale_stock",
        "sale_financial_risk",
        "stock_financial_risk",
    ],
    "data": [
        "security/ir.access.csv",
        "data/ir_sequence_data.xml",
        "views/sale_credit_approval_views.xml",
        "views/sale_order_views.xml",
        "views/res_config_settings_views.xml",
        "wizards/partner_risk_exceeded_views.xml",
    ],
    "demo": [
        "demo/credit_demo.xml",
    ],
    "installable": True,
    "application": False,
}
