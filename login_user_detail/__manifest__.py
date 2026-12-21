# -*- coding: utf-8 -*-
{
    'name': "User Log Details",
    'version': '18.0.1.0.0',
    'summary': """Login User Details & IP Address""",
    'description': """This module records login information of user""",
    'author': "Cybrosys Techno Solutions",
    'website': "https://www.cybrosys.com",
    'category': 'Tools',
    'depends': ['base'],
    'license': 'LGPL-3',
    'data': [
        'security/ir.model.access.csv',
        'views/login_user_views.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
