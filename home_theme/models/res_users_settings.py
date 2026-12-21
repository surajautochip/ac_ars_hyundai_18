from odoo import fields, models


class ResUsersSettings(models.Model):
    _inherit = 'res.users.settings'

    color_scheme = fields.Selection(
        selection=[
            ('light', 'Light'),
            ('dark', 'Dark'),
            ('auto', 'System'),
            # Dark within a per-user time window (e.g. 19:00–07:00). The
            # window fields + UI live in the Pro theme; the free service
            # still resolves the value so the schemes stay in one place.
            ('schedule', 'Scheduled'),
        ],
        string='Color Scheme',
        default='light',
    )
