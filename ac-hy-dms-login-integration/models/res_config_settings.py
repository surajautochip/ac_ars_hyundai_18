###############################################################################
# For copyright and license notices, see __manifest__.py file in root directory
###############################################################################
from odoo import api, fields, models
import logging


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    token_access = fields.Selection(
        selection=[
            ('all_users', 'All users'),
            ('internal_users', 'Internal users only'),
            ('external_users', 'External users only'),
        ],
        string='Token access',
        readonly=False,
        help='Indicates which type of users can login with token',
    )

    @api.model
    def get_values(self):
        # _logger.info("Executing get_values...")
        res = super(ResConfigSettings, self).get_values()
        param_obj = self.env['ir.config_parameter']
        token_access = param_obj.get_param('auth_token.token_access')
        res.update(token_access=token_access)
        return res

    def set_values(self):
        # _logger.info("Executing set_values...")
        super(ResConfigSettings, self).set_values()
        self.env['ir.config_parameter'].set_param(
            'auth_token.token_access', self.token_access or '')
