# -*- coding: utf-8 -*-
{
    'name': 'ARS Data Retention',
    'summary': 'Configure scheduled cleanup and archival of old records',
    'description': """
        Configure a model, retention age, and fields to clear for records older
        than the configured age. Optionally archive or delete matching records.
    """,
    'author': 'Autochip',
    'website': 'www.autochip.in',
    'category': 'Tools',
    'version': '18.0.1.0',
    'depends': ['base', 'web'],
    'data': [
        'security/ir.model.access.csv',
        'views/ars_data_retention_views.xml',
        'data/ir_cron.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
