###############################################################################
# For copyright and license notices, see __manifest__.py file in root directory
###############################################################################
import logging
from odoo import api, models

_logger = logging.getLogger(__name__)


class PortalWizardUser(models.TransientModel):
    _inherit = 'portal.wizard.user'

    def _create_user(self):
        _logger.info("Executing _create_user...")
        user = super()._create_user()
        user._set_default_token()
        return user
