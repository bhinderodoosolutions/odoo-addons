{
    "name": "Invoice PDF Grouped by Delivery Order",
    "summary": "Print customer invoice lines under the delivery order they were shipped in",
    "author": "Bhinder Odoo Solutions",
    "category": "Accounting/Accounting",
    "version": "1.0.0",
    "website": "https://github.com/bhinderodoosolutions/odoo-addons",
    "license": "AGPL-3",
    "depends": [
        "sale_stock",
        "sale_stock_picking_invoice_link",
    ],
    "data": [
        "views/res_config_settings_views.xml",
        "report/report_invoice.xml",
    ],
    "demo": [
        "demo/invoice_by_delivery_demo.xml",
    ],
    "installable": True,
    "application": False,
}
