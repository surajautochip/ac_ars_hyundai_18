# -*- coding: utf-8 -*-
import json
import os
import logging

from odoo import models, api, _
from odoo.exceptions import UserError
from odoo.http import JsonRPCDispatcher

_logger = logging.getLogger(__name__)

_original_handle_error = JsonRPCDispatcher.handle_error


def sanitized_handle_error(self, exc):
    response = _original_handle_error(self, exc)
    try:
        if getattr(response, 'mimetype', None) == 'application/json':
            content = response.get_data(as_text=True)
            data = json.loads(content)
            if isinstance(data, dict) and isinstance(data.get('error'), dict):
                err = data['error']
                err.pop('debug', None)
                if isinstance(err.get('data'), dict):
                    err['data'].pop('debug', None)
                    err['data'].pop('exception_type', None)
                response.set_data(json.dumps(data))
    except Exception:
        return response
    return response


if JsonRPCDispatcher.handle_error is not sanitized_handle_error:
    JsonRPCDispatcher.handle_error = sanitized_handle_error


class IrAttachment(models.Model):
    _inherit = 'ir.attachment'

    ALLOWED_EXTENSIONS = {
        'pdf', 'png', 'jpg', 'jpeg', 'gif',
        'doc', 'docx', 'xls', 'xlsx',
        'mp3', 'mp4', 'css', 'js',
    }
    ASSET_EXTENSIONS = {'svg', 'woff', 'woff2', 'ttf', 'eot', 'map', 'scss', 'less'}

    def _is_internal_asset(self, vals, filename):
        if self.env.su:
            return True
        if vals.get('res_model') in ('ir.ui.view', 'ir.asset'):
            return True
        url = vals.get('url') or ''
        if isinstance(url, str) and url.startswith('/web/'):
            return True
        if isinstance(filename, str) and filename.startswith('/web/'):
            return True
        return False

    def _validate_file_extension(self, filename):
        if not filename:
            return
        base_name = os.path.basename(filename.lower())
        ext = os.path.splitext(base_name)[1].lstrip('.')
        if not ext or ext in self.ASSET_EXTENSIONS:
            return
        if ext not in self.ALLOWED_EXTENSIONS or base_name.count('.') > 1:
            raise UserError(_(
                "File type not allowed. Allowed: pdf, png, jpg, jpeg, gif, doc, docx, xls, xlsx, mp3, mp4"
            ))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            filename = vals.get('name')
            if filename and not self._is_internal_asset(vals, filename):
                self._validate_file_extension(filename)
        return super().create(vals_list)

    def write(self, vals):
        filename = vals.get('name')
        if filename and not self._is_internal_asset(vals, filename):
            self._validate_file_extension(filename)
        return super().write(vals)


class IPCameraSecurity(models.Model):
    _inherit = 'ac.ars.ip.camera'

    SENSITIVE_FIELDS = ('user_name', 'name', 'password', 'local_ip', 'dir_name', 'server_location')

    def read(self, fields=None, load='_classic_read'):
        if fields and not self.env.su and not self.env.user.has_group('base.group_system'):
            fields = [f for f in fields if f not in self.SENSITIVE_FIELDS]
        return super().read(fields=fields, load=load)
