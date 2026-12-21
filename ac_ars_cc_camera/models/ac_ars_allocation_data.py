# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api

try:
    from odoo.addons.ars_cryptograph.models.models import _decrypt, _is_encrypted
except ImportError:
    def _is_encrypted(value):
        return False

    def _decrypt(value):
        return value

_logger = logging.getLogger(__name__)

class AcArsAllocationData(models.Model):
    _name = 'ac.ars.allocation.data'
    _description = 'Allocation Data'
    _rec_name = 'dms_ro_no'

    dms_ro_no = fields.Char("RO Number")
    partner_id = fields.Many2one('res.partner', 'Customer')
    user_id = fields.Many2one('res.users', 'User')
    company_id = fields.Many2one('res.company', 'Company')
    
    # Bay Planner Fields
    date_start = fields.Datetime("Start Date")
    date_end = fields.Datetime("End Date")
    resource_id = fields.Many2one('resource.resource', "Service Bay", domain=[('resource_category.name', 'ilike', 'Bay')])
    state = fields.Selection([
        ('queue', 'In Queue'),
        ('scheduled', 'Scheduled'),
        ('live', 'Live Stream'),
        ('hold', 'Paused'),
        ('done', 'Completed')
    ], default='queue', string="Status")
    
    def write(self, vals):
        res = super(AcArsAllocationData, self).write(vals)
        if 'state' in vals and not self.env.context.get('skip_token_pause'):
            tokens = self.env['ac.ars.live.stream.token'].sudo().search([
                ('dms_ro_number', 'in', self.ids), 
                ('state', '=', 'valid')
            ])
            if vals['state'] == 'hold':
                for token in tokens:
                    token.ac_ars_live_streaming_pause('other', 'Paused from Bay Planner')
            elif vals['state'] not in ('live', 'hold', 'queue'):
                for token in tokens:
                    token.finish_live_stream()
        if 'state' in vals:
            for rec in self:
                self.env['bus.bus']._sendone('ac_ars_live_stream_channel', 'stream_updated', {'id': rec.id})
        return res

    def action_resume_broadcast(self):
        self.ensure_one()
        _logger.info("action_resume_broadcast CALLED for ID: %s, RO: %s", self.id, self.dms_ro_no)
        
        token_obj = self.env['ac.ars.live.stream.token'].sudo().search([('dms_ro_number', '=', self.id)], limit=1)
        if token_obj and token_obj.status == 'hold':
            token_obj.ac_ars_live_streaming_resume()
            
        self.write({'state': 'live'})
        self.env['bus.bus']._sendone('ac_ars_live_stream_channel', 'stream_updated', {'id': self.id})
        _logger.info("State updated back to 'live' from hold")



    def action_start_broadcast(self):
        self.ensure_one()
        _logger.info("=========================================")
        _logger.info("action_start_broadcast CALLED for ID: %s, RO: %s", self.id, self.dms_ro_no)
        self.write({'state': 'live'})
        _logger.info("State updated to 'live'")

        # Generate live stream link dynamically via token model
        token_obj = self.env['ac.ars.live.stream.token'].with_context(active_test=False).search([('dms_ro_number', '=', self.id)], limit=1)
        if not token_obj:
            token_values = {
                'user_id': self.env.user.id,
                'date': fields.Date.today(),
                'state': 'valid',
                'status': 'live',
                'company_id': self.env.company.id,
                'partner_id': self.partner_id.id if self.partner_id else False,
                'dms_ro_number': self.id,
                'resource': self.resource_id.id if self.resource_id else False,
                'token': f"TOKEN-{self.id}",
                'url': "",
            }
            token_obj = self.env['ac.ars.live.stream.token'].sudo().create(token_values)
            _logger.info("Created Current LS Data (ac.ars.live.stream.token) ID: %s", token_obj.id)
        else:
            token_obj.sudo().write({
                'state': 'valid',
                'status': 'live',
                'active': True,
                'resource': self.resource_id.id if self.resource_id else False,
            })
            _logger.info("Reactivated Current LS Data (ac.ars.live.stream.token) ID: %s", token_obj.id)
        
        # ACTUALLY CALL PHP TO GET URL
        _logger.info("Generating live stream link...")
        res = token_obj.generate_live_stream_link()
        livestream_link = token_obj.url
        _logger.info("Generated Live Stream URL: %s", livestream_link)

        # START THE CAMERA STREAM EXPLICITLY
        _logger.info("Starting live stream proxy via NodeJS...")
        token_obj.ac_ars_live_streaming_camera_start()

        # COMMIT EARLY TO PREVENT RACE CONDITIONS
        self.env.cr.commit()

        # 1. Send Email (Native Odoo 18 Mail)
        mail_rec = False
        partner_email = self.partner_id.email if self.partner_id else False
        if partner_email and _is_encrypted(partner_email):
            partner_email = _decrypt(partner_email)
        _logger.info("Checking partner email: Partner ID=%s, Email=%s", self.partner_id.id if self.partner_id else None, partner_email)
        otp_val = getattr(token_obj, 'otp', False) or getattr(token_obj, 'otp_dealer', False) if token_obj else False
        pin_html = ""
        if otp_val:
            pin_html = f"""
                        <div style="margin: 15px 0; padding: 10px 15px; background-color: #f8f9fa; border-left: 4px solid #002C5F; border-radius: 4px;">
                            <span style="font-size: 14px; color: #555;">Your 4-Digit Access PIN: </span>
                            <strong style="font-size: 22px; color: #002C5F; letter-spacing: 3px;">{otp_val}</strong>
                        </div>"""

        if self.partner_id and partner_email:
            mail_values = {
                'subject': f"Live Stream Started for your vehicle: {self.dms_ro_no or 'N/A'}",
                'body_html': f"""
                    <div style="font-family: Arial, sans-serif; padding: 20px;">
                        <h2 style="color: #002C5F;">Your Vehicle is Live!</h2>
                        <p>Dear {self.partner_id.name},</p>
                        <p>Your vehicle is currently being serviced and you can watch the live stream by clicking the button below:</p>
                        {pin_html}
                        <a href="{livestream_link}" style="background-color: #002C5F; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px; font-weight: bold; display: inline-block; margin-top: 10px;">Watch Live Stream</a>
                    </div>
                """,
                'email_to': partner_email,
                'author_id': self.env.user.partner_id.id,
            }
            try:
                _logger.info("Creating mail.mail record...")
                mail_rec = self.env['mail.mail'].sudo().create(mail_values)
                if token_obj:
                    token_obj.sudo().write({'email_id': mail_rec.id})
                _logger.info("mail.mail record created. Calling send()...")
                mail_rec.send()
                _logger.info("Successfully sent Broadcast Email to %s", partner_email)
            except Exception as e:
                _logger.error("Failed to send Broadcast Email: %s", str(e))
        else:
            _logger.warning("Email not sent: No partner attached or partner has no email address.")

        # 2. Send SMS (Custom ac.ars.sms_api Integration)
        phone = False
        if self.partner_id:
            raw_phone = self.partner_id.mobile or self.partner_id.phone
            phone = _decrypt(raw_phone) if raw_phone and _is_encrypted(raw_phone) else raw_phone
        
        _logger.info("Checking partner phone: Phone=%s", phone)
        if phone:
            try:
                _logger.info("Creating ac.ars.sms.record...")
                # Use custom SMS API module
                sms_url_val = f"{livestream_link} (PIN: {otp_val})" if otp_val else livestream_link
                sms = self.env['ac.ars.sms.record'].sudo().create({
                    'name': self.partner_id.name,
                    'phone': phone,
                    'regno': self.dms_ro_no or '',
                    'url': sms_url_val,
                    'company_id': self.env.company.id,
                })
                if token_obj:
                    token_obj.sudo().write({'sms_id': sms.id})
                _logger.info("ac.ars.sms.record created. Calling sent_an_sms()...")
                res = sms.sent_an_sms()
                if res:
                    _logger.info("Successfully sent Broadcast SMS to %s via ac_ars_sms_api", phone)
                else:
                    _logger.error("Failed to send Broadcast SMS: Check sms.record state: %s | Reason: %s", sms.stage, sms.failed_reason)

                # 3. Send WhatsApp
                wa_url_val = f"{livestream_link} (PIN: {otp_val})" if otp_val else livestream_link
                whatsapp_config = False
                if 'ac.ars.whatsapp.config' in self.env:
                    _logger.info("Checking WhatsApp configuration...")
                    whatsapp_config = self.env['ac.ars.whatsapp.config'].sudo().search(
                        [('company_id', '=', self.env.company.id)], limit=1)
                    if not whatsapp_config:
                        whatsapp_config = self.env['ac.ars.whatsapp.config'].sudo().search([], limit=1)

                if whatsapp_config:
                    _logger.info("Calling send_whatsapp()...")
                    whatsapp_config.send_whatsapp(self.partner_id.name, phone, self.dms_ro_no or '', wa_url_val)
                    _logger.info("Successfully executed send_whatsapp to %s", phone)
                else:
                    _logger.info("Falling back to ac.ars.sms.record.sent_whatsapp_message()...")
                    sms.sent_whatsapp_message(
                        self.company_id or self.env.company, phone, self.partner_id.name, self.dms_ro_no or '', wa_url_val)
                    
            except Exception as e:
                _logger.error("Exception when sending Custom SMS/WhatsApp: %s", str(e))
        else:
            _logger.warning("SMS/WhatsApp not sent: Partner has no mobile or phone number.")
                
        _logger.info("=========================================")
        return {'token_id': token_obj.id if token_obj else False}

    def delete_ac_ars_allocation_data(self):
        _logger.info("Executing delete_ac_ars_allocation_data...")
        self.ensure_one()
        if self.state in ('queue', 'scheduled'):
            tokens = self.env['ac.ars.live.stream.token'].with_context(active_test=False).sudo().search([
                ('dms_ro_number', '=', self.id)
            ])
            if tokens:
                tokens.unlink()
            self.unlink()
            return True
        return False

    delete_allocation_data = delete_ac_ars_allocation_data

    @api.model
    def get_bay_planner_data(self, start_date=None, end_date=None, planner_id=None):
        # Fetch all planners for the dropdown
        planners = self.env['planner.calender'].search([('company_id', 'in', self.env.companies.ids)])
        planner_list = [{'id': p.id, 'name': p.name} for p in planners]

        # Determine active planner
        active_planner = None
        if planner_id and planner_id in planners.ids:
            active_planner = self.env['planner.calender'].browse(planner_id)

        # If planner_id was invalid/deleted or has no bays, prioritize a planner that has bays
        if not active_planner or not active_planner.exists() or not active_planner.member_ids:
            planners_with_bays = planners.filtered(lambda p: bool(p.member_ids))
            if planners_with_bays:
                active_planner = planners_with_bays[0]
            elif planners:
                active_planner = planners[0]

        bays = []

        if active_planner and active_planner.exists():
            # Fetch Bays
            for bay in active_planner.member_ids:
                bays.append({
                    'id': bay.id,
                    'name': bay.name,
                    'spec': "Standard Service",
                    'tech': bay.user_id.name if bay.user_id else "Unassigned"
                })

        # Safety Fallback: If no bays found in planner, check all active material bays in company
        if not bays:
            company_bays = self.env['resource.resource'].search([
                ('company_id', 'in', self.env.companies.ids),
                '|', ('resource_category.alpr_is_bay', '=', True),
                ('resource_type', '=', 'material')
            ])
            for bay in company_bays:
                bays.append({
                    'id': bay.id,
                    'name': bay.name,
                    'spec': "Standard Service",
                    'tech': bay.user_id.name if bay.user_id else "Unassigned"
                })

        # Fetch Allocations
        domain = []
        if start_date and end_date:
            domain = [
                '|',
                ('date_start', '=', False),
                '&',
                ('date_start', '>=', start_date + ' 00:00:00'),
                ('date_start', '<=', end_date + ' 23:59:59')
            ]
        
        domain.append(('company_id', 'in', self.env.companies.ids))
        alloc_records = self.search(domain)
        tokens = self.env['ac.ars.live.stream.token'].search([
            ('dms_ro_number', 'in', alloc_records.ids)
        ])
        token_by_alloc = {t.dms_ro_number.id: t.id for t in tokens if t.dms_ro_number}
        allocations = []
        for alloc in alloc_records:
            allocations.append({
                'id': alloc.id,
                'bay_id': alloc.resource_id.id if alloc.resource_id else False,
                'reg': alloc.dms_ro_no or "Unknown",
                'model': alloc.partner_id.name if alloc.partner_id else "Customer",
                'status': alloc.state or 'queue',
                'date_start': str(alloc.date_start) if alloc.date_start else False,
                'date_end': str(alloc.date_end) if alloc.date_end else False,
                'token_id': token_by_alloc.get(alloc.id, False),
            })

        return {
            'planners': planner_list,
            'active_planner_id': active_planner.id if (active_planner and active_planner.exists()) else False,
            'bays': bays,
            'allocations': allocations
        }

