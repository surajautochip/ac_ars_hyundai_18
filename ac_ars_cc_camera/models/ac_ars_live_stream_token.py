import logging
_logger = logging.getLogger(__name__)

import io
import re
import hmac
import base64
import hashlib
import secrets
import pytz
import urllib.parse
import threading
import requests
from datetime import datetime, timedelta
from xml.sax.saxutils import escape
from odoo import models, fields, api, http
from odoo.tools import DEFAULT_SERVER_DATETIME_FORMAT
import json

try:
    from odoo.addons.ars_cryptograph.models.models import _decrypt, _is_encrypted
except ImportError:
    def _is_encrypted(value):
        return False

    def _decrypt(value):
        return value


class AcArsLiveStreamToken(models.Model):
    _name = 'ac.ars.live.stream.token'
    _description = "Live Stream Token"
    _rec_name = "token"
    _order = "date"

    active = fields.Boolean('Active', default=True)
    state = fields.Selection([('draft', 'Draft'), ('valid', 'Valid'), ('invalid', 'Invalid')])
    date = fields.Date('Date')
    company_id = fields.Many2one('res.company', 'Company')
    user_id = fields.Many2one('res.users', 'User')
    plan_event_id = fields.Many2one('calendar.event', 'Plan Event')
    event_id = fields.Many2one('calendar.event', 'Actual Event')
    project_task_ids = fields.Many2many('project.task')
    sale_order_id = fields.Many2one('sale.order')
    partner_id = fields.Many2one('res.partner')
    email_id = fields.Many2one('mail.mail')
    dms_ro_number = fields.Many2one('ac.ars.allocation.data', 'RO Number')
    email_state = fields.Selection([('outgoing', 'Outgoing'), ('sent', 'Sent'), ('received', 'Received'),
                                    ('exception', 'Delivery Failed'), ('cancel', 'Cancelled')], related="email_id.state"
                                   )
    sms_id = fields.Many2one('ac.ars.sms.record')
    sms_stage = fields.Selection([('outgoing', 'Outgoing'), ('sent', 'Sent'), ('received', 'Received'),
                                  ('exception', 'Delivery Failed'), ('cancel', 'Cancelled'),
                                  ('not_found', 'Not Found')], related="sms_id.stage")
    resource = fields.Many2one('resource.resource')
    camera_rec_ids = fields.Many2many('ac.ars.camera.records')
    status = fields.Selection([('live', 'Live'), ('completed', 'Completed'), ('hold', 'Hold')])
    token = fields.Char()
    url = fields.Text()
    reason_selection = fields.Selection([('waiting for approval', 'Waiting For Customer Approval'),
                                         ('waiting for parts', 'Waiting For Parts'),
                                         ('waiting for diagnosis', 'Waiting For Diagnosis'),
                                         ('waiting for decision', 'Waiting for Decision'),
                                         ('other', 'Other')], string='Reason')

    other_reason = fields.Text('Remark')

    # ---- Hyundai OTP for tracking page ----
    otp_hash = fields.Char(copy=False)
    otp_expiry = fields.Datetime(copy=False)
    otp_attempts = fields.Integer(default=0, copy=False)
    otp_last_sent = fields.Datetime(copy=False)
    otp_dealer = fields.Char(string="OTP (Plain Text)", copy=False)

    def _otp_digest(self, code):
        return hashlib.sha256(f"{self.token}:{code}".encode()).hexdigest()

    def otp_send(self):
        self.ensure_one()
        email = self.partner_id.email or ''
        if email and _is_encrypted(email):
            try:
                email = _decrypt(email) or ''
            except Exception:
                email = ''
        if isinstance(email, bytes):
            email = email.decode('utf-8', 'ignore')
        email = email.strip()
        if not re.match(r'^[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$', email):
            return {'status': False, 'message': 'No valid email address found for this customer'}

        now = fields.Datetime.now()
        if self.otp_last_sent:
            last = fields.Datetime.to_datetime(self.otp_last_sent)
            if (now - last).total_seconds() < 60:
                return {'status': False, 'message': 'Please wait a minute before requesting a new code'}

        code = f"{secrets.randbelow(1000000):06d}"
        self.write({
            'otp_hash': self._otp_digest(code),
            'otp_dealer': code,
            'otp_expiry': now + timedelta(minutes=5),
            'otp_attempts': 0,
            'otp_last_sent': now,
        })

        srv = self.env['ir.mail_server'].sudo().search([], order='sequence', limit=1)
        sender = (srv.smtp_user or '').strip() if srv else ''
        if '@' not in sender:
            sender = False

        mail = self.env['mail.mail'].sudo().create({
            'subject': 'Your vehicle tracking verification code',
            'email_from': sender,
            'email_to': email,
            'auto_delete': False,
            'body_html': (
                f"<p>Hello {escape(self.partner_id.name or 'Customer')},</p>"
                f"<p>Your verification code is <b style=\"font-size:20px\">{code}</b></p>"
                f"<p>It is valid for 5 minutes. Do not share it with anyone.</p>"
            ),
        })
        mail.send(raise_exception=False)
        mail.invalidate_recordset(['state', 'failure_reason'])
        if mail.state != 'sent':
            _logger.error('OTP email failed: %s', mail.failure_reason)
            self.write({'otp_hash': False, 'otp_expiry': False, 'otp_last_sent': False})
            return {'status': False, 'message': 'Could not send the email. Please try again later'}

        name, _unused, domain = email.partition('@')
        return {'status': True, 'message': 'Code sent', 'email': f"{name[:1]}***@{domain}"}

    def otp_verify(self, code):
        self.ensure_one()
        now = fields.Datetime.now()
        if not self.otp_hash or not self.otp_expiry or now > fields.Datetime.to_datetime(self.otp_expiry):
            return {'status': False, 'message': 'Code expired. Please request a new one'}
        if self.otp_attempts >= 5:
            return {'status': False, 'message': 'Too many wrong attempts. Please request a new code'}
        if hmac.compare_digest(self.otp_hash, self._otp_digest(str(code or '').strip())):
            self.write({'otp_hash': False, 'otp_expiry': False, 'otp_attempts': 0})
            return {'status': True, 'message': 'Verified'}
        self.write({'otp_attempts': self.otp_attempts + 1})
        return {'status': False, 'message': 'Wrong code'}

    def finish_live_stream(self):
        _logger.info("Executing finish_live_stream...")
        try:
            user_tz = pytz.timezone(self.env.context.get('tz') or self.env.user.tz or 'UTC')
            c = fields.Datetime.now()
            today = (c.replace(tzinfo=pytz.utc).astimezone(user_tz)).strftime(DEFAULT_SERVER_DATETIME_FORMAT)
            if self.plan_event_id:
                try:
                    if hasattr(self.plan_event_id, 'stop'):
                        self.plan_event_id.write({'stop_datetime': self.plan_event_id.stop})
                    elif hasattr(self.plan_event_id, 'date_end'):
                        self.plan_event_id.write({'date_end': today})
                except Exception as ex:
                    _logger.warning("Ignoring write error on plan_event_id: %s", ex)
            if self.event_id:
                try:
                    self.event_id.write({'stop_datetime': today})
                except Exception as ex:
                    _logger.warning("Ignoring write error on event_id: %s", ex)
            res = self.env['calendar.event'].close_ccip(self.token)
            
            try:
                self.ac_ars_live_streaming_camera_stop()
            except Exception as cam_e:
                _logger.warning("Camera stop skipped or failed: %s", cam_e)
                
            try:
                if self.project_task_ids:
                    stage = self.env.ref('ac_rms.rms_stage4', raise_if_not_found=False)
                    if not stage:
                        stage = self.env['project.task.type'].sudo().browse(39).exists()
                    if stage:
                        self.project_task_ids.write({'stage_id': stage.id})
            except Exception as task_e:
                _logger.warning("Failed to update project task stage: %s", task_e)
            self.state = 'invalid'
            self.status = 'completed'
            self.active = False
            
            if self.dms_ro_number and self.dms_ro_number.state != 'done':
                self.dms_ro_number.write({'state': 'done'})
                self.env['bus.bus']._sendone('ac_ars_live_stream_channel', 'stream_updated', {'id': self.dms_ro_number.id})
            
            # Create a record in Total Data (ac.ars.live.streaming)
            try:
                # Calculate a start time (fallback to token's create_date or today)
                start_dt = self.create_date if self.create_date else fields.Datetime.now()
                end_dt = fields.Datetime.now()
                
                # Try to find existing Total Data record to prevent duplicates
                total_data = self.env['ac.ars.live.streaming'].search([('name', '=', self.token)], limit=1)
                if not total_data:
                    self.env['ac.ars.live.streaming'].create({
                        'name': self.token or f"TOKEN-{self.id}",
                        'date': start_dt,
                        'stream_start_time': start_dt,
                        'stream_end_time': end_dt,
                        'cust_name': self.partner_id.name if self.partner_id else (self.dms_ro_number.partner_id.name if self.dms_ro_number else ''),
                        'vehicle_no': self.dms_ro_number.dms_ro_no if self.dms_ro_number else (self.plan_event_id.name if self.plan_event_id else ''),
                        'dms_ro_number': self.dms_ro_number.id if self.dms_ro_number else False,
                        'company_id': self.company_id.id or self.env.company.id,
                        'state': 'finished'
                    })
            except Exception as inner_e:
                _logger.error("Failed to create Total Data record: %s", inner_e)

            return True
        except Exception as e:
            _logger.error("Error while stopping the live stream: %s", e)
            return False

    def call_finish_live_stream(self):
        _logger.info("Executing call_finish_live_stream...")
        for token in self.env['ac.ars.live.stream.token'].search([('state', '=', 'valid')]):
            token.finish_live_stream()
        return {}

    def cron_finish_live_stream(self):
        _logger.info("Executing cron_finish_live_stream...")
        self.call_finish_live_stream()

    def generate_live_stream_link(self):
        _logger.info("Executing generate_live_stream_link...")
        res = self.event_id.push_ccip(self.resource)
        if res and res.get('token') and res.get("url"):
            url_decode = urllib.parse.unquote(res.get("url"))
            self.write({'token': res.get('token'), 'url': url_decode})
            return True
        else:
            return False

    def ac_ars_live_streaming_send_mail(self):
        _logger.info("Executing ac_ars_live_streaming_send_mail...")
        template = self.env.ref('ac_ars_cc_camera.mail_template_ac_ars_live_streaming__notification')
        email_to = self.partner_id.email
        email_to = _decrypt(email_to) if email_to and _is_encrypted(email_to) else email_to
        email = template.send_mail(self.id, email_values={'email_to': email_to}, force_send=True)
        self.email_id = int(email)
        return True

    def ac_ars_live_streaming_send_sms(self):
        _logger.info("Executing ac_ars_live_streaming_send_sms...")
        now = datetime.now()
        phone = self.partner_id.phone
        phone = _decrypt(phone) if phone and _is_encrypted(phone) else phone
        regno = self.plan_event_id.name or (self.dms_ro_number.dms_ro_no if self.dms_ro_number else '')
        sms_values = {'name': self.partner_id.name, 'phone': phone, 'regno': regno,
                      'company_id': self.company_id.id, 'date': now, 'url': self.url}
        create_and_send_sms = self.env['ac.ars.sms.record'].create(sms_values)
        res = create_and_send_sms.sent_an_sms()
        self.sms_id = create_and_send_sms.id

        # 2. Execute WhatsApp
        try:
            _logger.info("Checking WhatsApp configuration...")
            whatsapp_config = False
            if 'ac.ars.whatsapp.config' in self.env:
                whatsapp_config = self.env['ac.ars.whatsapp.config'].sudo().search(
                    [('company_id', '=', self.company_id.id)], limit=1)
                if not whatsapp_config:
                    whatsapp_config = self.env['ac.ars.whatsapp.config'].sudo().search([], limit=1)

            if whatsapp_config:
                _logger.info("Calling send_whatsapp()...")
                whatsapp_config.send_whatsapp(self.partner_id.name, phone, regno, self.url)
                _logger.info("Successfully executed send_whatsapp to %s", phone)
            else:
                _logger.info("Falling back to ac.ars.sms.record.sent_whatsapp_message()...")
                create_and_send_sms.sent_whatsapp_message(
                    self.company_id, phone, self.partner_id.name, regno, self.url)
        except Exception as e:
            _logger.error("Exception when executing WhatsApp: %s", str(e))

        return res

    def _is_hls_stream_live(self, cam):
        if not (cam and cam.server_location and cam.dir_name and self.resource and self.resource.name and cam.record_stream_file):
            return False
        raw_srv = str(cam.server_location).strip().rstrip('/')
        base_url = raw_srv if raw_srv.startswith(('http://', 'https://')) else f"http://{raw_srv}"
        if '/streams' not in base_url:
            base_url = f"{base_url}/streams"
        m3u8_url = f"{base_url}/{cam.dir_name}/{self.resource.name}/{cam.record_stream_file}.m3u8"
        try:
            resp = requests.get(m3u8_url, timeout=2)
            if resp.status_code != 200 or '#EXTM3U' not in resp.text:
                return False
            last_mod = resp.headers.get('Last-Modified')
            if last_mod:
                from email.utils import parsedate_to_datetime
                mod_dt = parsedate_to_datetime(last_mod)
                now_dt = datetime.now(mod_dt.tzinfo) if mod_dt.tzinfo else datetime.utcnow()
                if (now_dt - mod_dt).total_seconds() > 30:
                    return False
            return True
        except Exception:
            return False

    def ac_ars_live_streaming_camera_start(self):
        _logger.info("Executing ac_ars_live_streaming_camera_start...")
        global camera_record
        res, cameras = {}, []
        if self.camera_rec_ids and self.status != 'hold':
            for cam_rec in self.camera_rec_ids:
                cam_obj = cam_rec.camera_id
                if cam_rec.status == 'exception' or not self._is_hls_stream_live(cam_obj):
                    if cam_obj and cam_obj not in cameras:
                        cameras.extend(cam_obj)
            if not cameras:
                res.update({'status': True,
                            'message': 'Cameras are started'})
                return res
        self.status = 'live'
        for cam in cameras if cameras != [] else self.resource.ip_address:
            cam_pid = getattr(cam, 'camera_pid', 0)
            is_running = getattr(cam, 'is_running', False)
            if cam_pid and is_running:
                ping_ok = False
                try:
                    ping_url = f"http://{cam.server_location}/ping?pid={cam_pid}"
                    ping_params = {
                        'dealer': self.company_id.name,
                        'message': 'Pinging the cam........',
                    }
                    response = requests.get(url=ping_url, params=ping_params, timeout=5)
                    _logger.info("Ping response from camera %s: %s", ping_url, response.status_code)
                    ping_ok = (response.status_code == 200)
                except Exception as ping_e:
                    _logger.warning("Ping failed for running camera %s: %s", cam.id, ping_e)
                if ping_ok and self._is_hls_stream_live(cam):
                    res.update({'status': True})
                    continue
                cam_reset = {}
                if hasattr(cam, 'camera_pid'):
                    cam_reset['camera_pid'] = 0
                if hasattr(cam, 'is_running'):
                    cam_reset['is_running'] = False
                if cam_reset:
                    cam.sudo().write(cam_reset)

            cam_ip = cam._decrypt_password(cam.name)
            cam_uname = cam._decrypt_password(cam.user_name)
            cam_pwd = cam._decrypt_password(cam.password)
            URL = (
                f"http://{cam.server_location}/start?ip={cam_ip}&port={cam.http_port}"
                f"&uname={cam_uname}&pwd={cam_pwd}&path={cam.dir_name}"
                f"&BAY={self.resource.name}&name={cam.record_stream_file}"
            )
            camera_data = {'company_id': self.company_id.id, 'camera_id': cam.id,
                           'cam_status': cam.rtsp_status,
                           'status': 'recording',
                           }
            ac_ars_camera_details = {}
            camera_record = False
            try:
                camera_record = self.env['ac.ars.camera.records'].create(camera_data)
                rtsp_url = cam.get_rtsp_url()
                if rtsp_url:
                    response = requests.get(
                        url=URL,
                        params={
                            'RTSP_URL': rtsp_url,
                            'cam_url': camera_record.id,
                            'recording': cam.recording,
                            'reels_time': cam.reel_time,
                            'dealer': self.company_id.name,
                            'message': 'Generate a new streaming......',
                        },
                        timeout=10,
                    )
                    cam_response = response.text
                    new_pid = int(cam_response) + 1
                    ac_ars_camera_details.update({'cam_pid': new_pid})
                    cam_vals = {}
                    if hasattr(cam, 'camera_pid'):
                        cam_vals['camera_pid'] = new_pid
                    if hasattr(cam, 'is_running'):
                        cam_vals['is_running'] = True
                    if cam_vals:
                        cam.sudo().write(cam_vals)
                    res.update({'status': True})
                else:
                    ac_ars_camera_details.update({'status': 'exception',
                                           'cam_pid': 'NOT FOUND',
                                           'cam_status': cam.rtsp_status,
                                           'error_exception': 'Camera not reachable or Wrong URL'})
                    if 'status' in res and res['status']:
                        res.update({'status': False,
                                    'message': 'One camera could not able to access! Do you want to retry?'})
                    else:
                        res.update({'status': False,
                                    'message': 'Camera could not able to access! Do you want to retry?'})
            except Exception as e:
                camera_data.update({'status': 'exception', 'cam_pid': 'NOT FOUND', 'error_exception': str(e)})
                if not camera_record:
                    camera_record = self.env['ac.ars.camera.records'].create(camera_data)
                else:
                    camera_record.write({'status': 'exception', 'cam_pid': 'NOT FOUND', 'error_exception': str(e)})
                self.write({'camera_rec_ids': [(4, camera_record.id)]})
                return {'status': False, 'cam_pid': 'NOT FOUND', 'error_exception': str(e),
                        'message': 'Could not able to access the Camera server! Do you want to retry?'}
            camera_record.write(ac_ars_camera_details)
            self.write({'camera_rec_ids': [(4, camera_record.id)]})
            camera_record.start_recording()
        return res

    def ac_ars_live_streaming_camera_stop(self):
        _logger.info("Executing ac_ars_live_streaming_camera_stop...")
        result = {}
        for cam_rec in self.camera_rec_ids:
            _logger.info("Evaluating cam_rec %s: cam_pid=%s, status=%s", cam_rec.id, cam_rec.cam_pid, cam_rec.status)
            if cam_rec.cam_pid != 'NOT FOUND' and cam_rec.status == 'recording':
                try:
                    params = {
                        'cam_url': cam_rec.id,
                        'recording': cam_rec.camera_id.recording,
                        'reels_time': cam_rec.camera_id.reel_time,
                        'dealer': cam_rec.camera_id.company_id.name,
                        'message': 'Requesting for a stop streaming......',
                    }
                    cam_rec.status = 'processing'
                    cam_vals = {}
                    if hasattr(cam_rec.camera_id, 'camera_pid'):
                        cam_vals['camera_pid'] = 0
                    if hasattr(cam_rec.camera_id, 'is_running'):
                        cam_vals['is_running'] = False
                    if cam_vals:
                        cam_rec.camera_id.sudo().write(cam_vals)
                    if cam_rec.cam_pid != 'NOT FOUND':
                        url = f"http://{cam_rec.camera_id.server_location}/stop?pid={cam_rec.cam_pid}"
                        _logger.info("Stopping camera via URL: %s", url)
                        response = requests.get(url=url, params=params, timeout=10)
                        _logger.info("Stop response: %s", response.status_code)
                        if response.status_code == 200:
                            cam_rec.stop_recording()
                        result.update({'response': response, 'status': response.status_code})
                    else:
                        result.update({'response': 'NOT FOUND', 'status': 404})
                except Exception as e:
                    _logger.error("Exception stopping camera: %s", e)
                    cam_rec.write({'error_exception': str(e)})
                    result.update({'response': str(e), 'status': 500})
            else:
                _logger.warning("Condition not met to stop camera %s. Setting exception.", cam_rec.id)
                cam_rec.write({'status': 'exception'})
                result.update({'response': 'NOT FOUND', 'status': 404})
        return result

    def calendar_event_resume(self):
        _logger.info("Executing calendar_event_resume...")
        resource = self.resource
        for task in self.project_task_ids:
            if hasattr(task, 'timesheet_ids'):
                tech_entrys = task.timesheet_ids.filtered(
                    lambda x: getattr(x, 'entry_type', False) == 'actual'
                    and getattr(x, 'resource_name', False) == resource
                    and not getattr(x, 'is_release', False)
                )
                if tech_entrys:
                    tech_entry = tech_entrys[-1]
                    self.timesheet_create_resource_wise(tech_entry, task, 'Tech')
                    bay_entry = task.timesheet_ids.filtered(
                        lambda x: getattr(x, 'entry_type', False) == 'actual'
                        and getattr(x, 'resource_name', False) == getattr(tech_entry, 'mapped_bay_resource', False)
                        and not getattr(x, 'end_datetime', False)
                    )
                    if not bay_entry:
                        self.timesheet_create_resource_wise(tech_entry, task, 'Bay')
            stage = self.env['project.task.type'].search([('sequence', '=', 1)], limit=1)
            if stage:
                task.stage_id = stage.id
            if self.sale_order_id and hasattr(self.sale_order_id, 'main_process_id'):
                main_process = self.env.ref("ac_rms.main_process10", raise_if_not_found=False)
                self.sale_order_id.write({'main_process_id': main_process.id if main_process else False})
            return {}

    def ac_ars_live_streaming_resume(self):
        _logger.info("Executing ac_ars_live_streaming_resume...")
        self.ac_ars_live_streaming_camera_start()
        if self.status != 'live':
            self.status = 'live'
        if self.dms_ro_number and self.dms_ro_number.state != 'live':
            try:
                self.dms_ro_number.with_context(skip_token_pause=True).write({'state': 'live'})
                self.env['bus.bus']._sendone('ac_ars_live_stream_channel', 'stream_updated', {'id': self.dms_ro_number.id})
            except Exception as e:
                _logger.error("Error updating dms_ro_number state to live: %s", e)
        self.calendar_event_resume()
        return True

    def ac_ars_live_streaming_pause(self, reason=None, remark=None):
        _logger.info("Executing ac_ars_live_streaming_pause...")
        if self.state == 'valid':
            self.write({
                'status': 'hold',
                'reason_selection': reason,
                'other_reason': remark
            })
            if self.dms_ro_number and self.dms_ro_number.state != 'hold':
                try:
                    self.dms_ro_number.with_context(skip_token_pause=True).write({'state': 'hold'})
                    self.env['bus.bus']._sendone('ac_ars_live_stream_channel', 'stream_updated', {'id': self.dms_ro_number.id})
                except Exception as e:
                    _logger.error("Error updating dms_ro_number state to hold: %s", e)
            try:
                self.ac_ars_live_streaming_camera_stop()
            except Exception as e:
                _logger.error("Error stopping camera: %s", e)
            try:
                self.calendar_event_pause()
            except Exception as e:
                _logger.error("Error in calendar_event_pause: %s", e)
        return True

    def calendar_event_pause(self):
        _logger.info("Executing calendar_event_pause...")
        for task in self.project_task_ids:
            if hasattr(task, 'timesheet_ids'):
                task.sudo().timesheet_ids.filtered(
                    lambda x: hasattr(x, 'entry_type') and getattr(x, 'entry_type') == 'actual'
                    and hasattr(x, 'end_datetime') and not getattr(x, 'end_datetime')
                ).write({'end_datetime': fields.Datetime.now()})

                resource = self.resource
                resource_type_id = False
                if hasattr(resource, 'resource_category') and getattr(resource, 'resource_category'):
                    resource_type_id = resource.resource_category.id

                employee = self.env['hr.employee'].search([('user_id', '=', self.env.user.id)], limit=1) if 'hr.employee' in self.env else False
                status2 = self.env.ref("ac_rms.status2", raise_if_not_found=False)

                timesheet_data_entry = {
                    'account_id': 1,
                    'date': fields.Datetime.now(),
                    'status': status2.id if status2 else False,
                    'entry_type': 'actual',
                    'resource_type': resource_type_id,
                    'resource_name': resource.id if hasattr(resource, 'id') else False,
                    'start_datetime': fields.Datetime.now(),
                    'end_datetime': False,
                    'break_reason': self.reason_selection if getattr(self, 'reason_selection', '') != 'others' else getattr(self, 'other_reason', ''),
                    'employee_id': employee.id if employee else False,
                    'name': task.name
                }
                task.sudo().timesheet_ids = [(0, 0, timesheet_data_entry)]
            stage = self.env.ref("ac_rms.rms_stage3", raise_if_not_found=False)
            if stage:
                task.stage_id = stage.id

        main_process = self.env.ref("ac_rms.main_process11", raise_if_not_found=False)
        if main_process and self.sale_order_id and hasattr(self.sale_order_id, 'main_process_id'):
            self.sale_order_id.write({'main_process_id': main_process.id})
            
        current_time = fields.Datetime.now()
        
        if self.event_id:
            self.event_id.write({
                'stop': current_time,
                'stop_date': fields.Date.today(),
                'stop_datetime': current_time
            })

    def timesheet_create_resource_wise(self, resource, task, category):
        _logger.info("Executing timesheet_create_resource_wise...")
        if not hasattr(task, 'timesheet_ids'):
            return {}
        uid = self.user_id.id if self.user_id else self.env.user.id
        employee = self.env['hr.employee'].search([('user_id', '=', uid)], limit=1) if 'hr.employee' in self.env else False
        
        status1 = self.env.ref("ac_rms.status1", raise_if_not_found=False)
        
        resource_type_id = False
        resource_name_id = False
        
        if category == 'Tech' and hasattr(resource, 'resource_name') and resource.resource_name:
            if hasattr(resource.resource_name, 'resource_category') and resource.resource_name.resource_category:
                resource_type_id = resource.resource_name.resource_category.id
            resource_name_id = resource.resource_name.id
        elif category == 'Bay' and hasattr(resource, 'mapped_bay_resource') and resource.mapped_bay_resource:
            if hasattr(resource.mapped_bay_resource, 'resource_category') and resource.mapped_bay_resource.resource_category:
                resource_type_id = resource.mapped_bay_resource.resource_category.id
            resource_name_id = resource.mapped_bay_resource.id
            
        timesheet_data_entry = {
            'account_id': 1,
            'date': fields.Datetime.now(),
            'status': status1.id if status1 else False,
            'entry_type': 'actual',
            'resource_type': resource_type_id,
            'resource_name': resource_name_id,
            'start_datetime': fields.Datetime.now(),
            'end_datetime': False,
            'break_reason': False,
            'employee_id': employee.id if employee else False,
            'name': task.name
        }
        task.sudo().timesheet_ids = [(0, 0, timesheet_data_entry)]
        return {}


class AcArsPlannerCalendarEvent(models.Model):
    _inherit = 'calendar.event'
    ac_ars_live_stream_token_id = fields.Many2one('ac.ars.live.stream.token')

    def create_token(self, res):
        _logger.info("Executing create_token...")
        token_obj = self.env['ac.ars.live.stream.token'].create(res)
        return token_obj

    def _get_php_camera_base_url(self):
        base = self.env['ir.config_parameter'].sudo().get_param(
            'ac_ars_cc_camera.php_camera_base_url',
            'http://192.168.101.111:4500/camera',
        )
        return (base or 'http://192.168.101.111:4500/camera').rstrip('/')

    def push_ccip(self, bay_obj):
        res = {}
        querystring = {}
        cr = self._cr
        company = self.env.company
        val = 0
        querystring['company_name'] = str(company.name)
        querystring['bay_name'] = bay_obj.name
        for ip in bay_obj.ip_address:
            val = val + 1
            querystring['username' + str(val)] = ip._decrypt_password(ip.user_name)
            querystring['password' + str(val)] = ip._decrypt_password(ip.password)
            querystring['ip' + str(val)] = ip._decrypt_password(ip.name)
        try:
            url = f"{self._get_php_camera_base_url()}/index.php/geturl"
            response = requests.request("POST", url, params=querystring, timeout=5)
            _logger.info('Response from PHP server %s', response.text)
            if response.text:
                response = json.loads(response.text)
                if response.get('status'):
                    _logger.info('Token Generated and updated.')
                    res.update({'token': response.get('token'), 'url': response.get('url')})
                    return res
            else:
                return res
        except Exception as e:
            _logger.error('Error while generate token!!!!!!!!!! %s', e)
            return res

    @api.model
    def close_ccip(self, event_token):
        res = {}
        token = event_token
        try:
            url = f"{self._get_php_camera_base_url()}/index.php/stop"
            response = requests.request("GET", url, params={'token': token}, timeout=2)
            _logger.error('RESPONSE.........: %s', response.text)
            if response.text:
                response = json.loads(response.text)
                res.update({'response': response})
            return res
        except Exception as e:
            _logger.error('Error while generate token!!!!!!!!!! %s', e)
            return res



