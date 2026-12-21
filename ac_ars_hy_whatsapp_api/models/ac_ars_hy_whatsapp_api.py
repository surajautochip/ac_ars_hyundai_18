# -*- coding: utf-8 -*-
import requests
import json
import logging
from odoo import models, fields, api

_logger = logging.getLogger(__name__)

class AcArsWhatsappConfig(models.Model):
    _name = 'ac.ars.whatsapp.config'
    _description = 'WhatsApp Configuration'

    temp_name = fields.Text("Message Template", help="Use {name}, {regno}, {url} as placeholders")
    company_id = fields.Many2one('res.company')

    # Chat360 Configuration Fields (Hyundai O11 commit eaa4543)
    key = fields.Char("API Key", default="Api-Key mrDJhIoj.uxMhXnKwPMSG1T634dM5U8La5P3nU0sm")
    url = fields.Char("URL", default="https://app.chat360.io/service/v2/task")
    client_number = fields.Char("Client Number", default="919711278302")
    template_title = fields.Char("Template Title", default="svc_servicebay")
    template_code = fields.Char("Template Code", default="en_GB")

    state = fields.Selection([('valid', 'Outgoing'), ('invalid', 'Invalid'), ('exception', 'Exception')])
    exception = fields.Char("Exception")

    def send_whatsapp(self, customer_name, customer_phone, plate_no, url_link):
        _logger.info("Executing send_whatsapp (Chat360)...")
        try:
            req_url = (self.url or 'https://app.chat360.io/service/v2/task').strip()
            api_key = (self.key or 'Api-Key mrDJhIoj.uxMhXnKwPMSG1T634dM5U8La5P3nU0sm').strip()
            if not api_key.startswith('Api-Key ') and 'chat360' in req_url:
                api_key = f"Api-Key {api_key}"

            headers = {
                "Authorization": api_key,
                "Content-Type": "application/json",
            }

            raw_phone = str(customer_phone).strip() if customer_phone else ''
            receiver_number = raw_phone[-10:] if len(raw_phone) >= 10 else raw_phone
            dealer_code = (self.company_id.dealer_code if self.company_id and hasattr(self.company_id, 'dealer_code') else '') or ''

            payload = {
                "task_name": "whatsapp_push_notification",
                "extra": dealer_code,
                "task_body": [
                    {
                        "client_number": self.client_number or "919711278302",
                        "receiver_number": receiver_number,
                        "country_code": "+91",
                        "template_data": {
                            "param_data": {
                                "X": str(customer_name) if customer_name else "",
                                "Y": str(plate_no) if plate_no else "",
                                "Z": str(url_link) if url_link else "",
                            },
                            "template_title": self.template_title or "svc_servicebay",
                            "template_code": self.template_code or "en_GB",
                            "button_param_data": {},
                        },
                    }
                ],
            }

            req_payload = json.dumps(payload)
            _logger.info("Sending Chat360 WhatsApp to: %s", receiver_number)
            x = requests.post(url=req_url, json=payload, headers=headers, timeout=15)
            _logger.info("Chat360 WhatsApp Response (%s): %s", x.status_code, x.text)

            self.env['ac.ars.whatsapp.log'].sudo().create({
                'name': customer_name,
                'mobile': customer_phone,
                'send_date': fields.Datetime.now(),
                'state': 'sent' if x.status_code in [200, 201] else 'exception',
                'description': req_payload,
                'exception': x.text if x.status_code not in [200, 201] else '',
                'whatsapp_config': self.id,
                'company_id': self.company_id.id if self.company_id else False,
            })

            return x.text
        except Exception as e:
            _logger.exception("Error while sending Chat360 WhatsApp")
            return str(e)


class AcArsWhatsappLog(models.Model):
    _name = 'ac.ars.whatsapp.log'
    _description = 'WhatsApp Log'

    name = fields.Char()
    code = fields.Char()
    transid = fields.Char()
    description = fields.Text()
    send_date = fields.Datetime()
    mobile = fields.Char()
    state = fields.Selection([('outgoing', 'Outgoing'), ('sent', 'Sent'), ('received', 'Received'),
                              ('exception', 'Delivery Failed'), ('cancel', 'Cancelled')])
    exception = fields.Text()
    partner_id = fields.Many2one('res.partner')
    whatsapp_config = fields.Many2one('ac.ars.whatsapp.config')
    user_id = fields.Many2one('res.users')
    company_id = fields.Many2one('res.company')
