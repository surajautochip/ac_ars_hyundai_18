# -*- coding: utf-8 -*-
import hashlib
import logging
from cryptography.fernet import Fernet, InvalidToken
from odoo import models, fields, api

_logger = logging.getLogger(__name__)

# HARDCODED KEY (must remain identical to Odoo 11 ars_cryptograph to decrypt migrated records)
SECRET_KEY = "bKXZ_G9EzXH7U3GZf4AuwVQaoBML3WRXkpbgX51RgIw="


def get_cipher():
    return Fernet(SECRET_KEY.encode())


def _is_encrypted(value):
    return isinstance(value, str) and value.startswith('gAAAAA')


def _encrypt(value):
    if not value or _is_encrypted(value):
        return value
    return get_cipher().encrypt(value.encode()).decode()


def _decrypt(value):
    if not value or not _is_encrypted(value):
        return value
    try:
        return get_cipher().decrypt(value.encode()).decode()
    except InvalidToken:
        return value


def hash_phone(phone):
    if not phone:
        return False
    return hashlib.sha256(phone.encode()).hexdigest()


def hash_email(email):
    if not email:
        return False
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


class ResPartnerCryptograph(models.Model):
    _inherit = 'res.partner'

    hash_mobile = fields.Char(string='Hash Mobile', index=True)
    hash_email = fields.Char(string='Hash Email', index=True)

    @api.model
    def cron_generate_partner_hashes(self):
        limit = 1000
        last_id = 0
        while True:
            partners = self.env['res.partner'].search([
                ('id', '>', last_id),
                '|',
                ('phone', '!=', False),
                ('email', '!=', False),
            ], limit=limit, order='id asc')
            if not partners:
                break
            for partner in partners:
                vals = {}
                if partner.phone and not partner.hash_mobile:
                    raw_phone = _decrypt(partner.phone) if _is_encrypted(partner.phone) else partner.phone
                    vals['hash_mobile'] = hash_phone(raw_phone)
                if partner.email and not partner.hash_email:
                    raw_email = _decrypt(partner.email) if _is_encrypted(partner.email) else partner.email
                    vals['hash_email'] = hash_email(raw_email)
                if vals:
                    partner.write(vals)
            last_id = partners[-1].id
            self.env.cr.commit()
            self.env.invalidate_all()
