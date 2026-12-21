# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api
from odoo.http import request

_logger = logging.getLogger(__name__)


class LoginUserDetail(models.Model):
    _name = 'login.detail'
    _description = 'Login User Details'
    _order = 'date_time desc, id desc'

    name = fields.Char(string="User Name")
    date_time = fields.Datetime(string="Login Date And Time", default=fields.Datetime.now)
    ip_address = fields.Char(string="IP Address")


class ResUsersLoginDetail(models.Model):
    _inherit = 'res.users'

    def _check_credentials(self, credential, env):
        result = super()._check_credentials(credential, env)
        ip_address = False
        try:
            if request and getattr(request, 'httprequest', None):
                ip_address = request.httprequest.environ.get('REMOTE_ADDR')
        except RuntimeError:
            ip_address = False
        self.env['login.detail'].sudo().create({
            'name': self.name,
            'ip_address': ip_address or 'N/A',
        })
        return result
