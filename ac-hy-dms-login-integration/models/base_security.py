# -*- coding: utf-8 -*-
import re
from odoo import api, models, _
from odoo.exceptions import ValidationError


class BaseModelSecurity(models.AbstractModel):
    _inherit = 'base'

    SKIP_SCAN_MODELS = {
        'ir.ui.view',
        'ir.asset',
        'ir.attachment',
        'ir.actions.report',
        'ir.module.module',
        'mail.template',
        'mail.mail',
    }

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._scan_for_malicious_content(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._scan_for_malicious_content(vals)
        return super().write(vals)

    def _scan_for_malicious_content(self, vals):
        if self.env.su or self.env.uid == 1 or self._name in self.SKIP_SCAN_MODELS:
            return

        pattern = r'\.(jsp|php|exe|sh|bat|cgi)\b'
        for field_name, value in vals.items():
            if isinstance(value, str):
                if re.search(pattern, value, re.IGNORECASE):
                    raise ValidationError(
                        _("Security Error: Forbidden file extension (.jsp/.php/.exe/.sh/.bat/.cgi) found in field '%s'.")
                        % field_name
                    )
                if '<script' in value.lower():
                    raise ValidationError(
                        _("Security Error: Script tags are not allowed in field '%s'.")
                        % field_name
                    )
