# -*- coding: utf-8 -*-

from odoo import models, fields, api
from odoo.tools import DEFAULT_SERVER_DATETIME_FORMAT
from datetime import date, datetime, timedelta, time
from dateutil.relativedelta import relativedelta
import logging
import requests
import json
import os
import socket

_logger = logging.getLogger(__name__)

def ping_me(ip_address):
    _logger.info("Executing ping_me...")
    # This should be replaced with a proper ping or API call.
    hostname = ip_address[:-5] if len(ip_address) > 5 else ip_address
    response = os.system(f"ping -n 1 {hostname}") # Windows
    return response == 0

def pscan(target, port):
    _logger.info("Executing pscan...")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(0.5)
    try:
        port = int(port)
        sock.connect((target, port))
        sock.close()
        return True
    except Exception as e:
        sock.close()
        return False

class AcArsLiveStreaming(models.Model):
    _name = 'ac.ars.live.streaming'
    _description = 'Live Streaming'

    name = fields.Char(string="Token")
    date = fields.Datetime(string="Date")
    cust_name = fields.Char(string="Customer Name")
    vehicle_no = fields.Char(string="Vehicle No")
    stream_start_time = fields.Datetime(string="Streaming Start Time")
    stream_end_time = fields.Datetime(string="Streaming End Time")
    streaming_duration = fields.Char(string="Streaming Duration", compute='_compute_time', store=True)
    views_duration = fields.Char(string="Views Duration", compute='_compute_views_duration', default='0 sec', store=False, compute_sudo=True)
    click_count = fields.Integer(string="Count Of Click", compute='_compute_click_count', store=True)
    live_stream_ids = fields.One2many('ac.ars.live.streaming.line', 'line_stream_id')
    state = fields.Selection([('progress', 'In progress'), ('finished', 'Finished')])
    company_id = fields.Many2one('res.company', "Company")
    city = fields.Char(string="City")
    area = fields.Char(string="Area")
    region = fields.Char(string="Region")
    retrive = fields.Boolean()
    send_to_server = fields.Boolean()
    is_viewing = fields.Boolean(string="Customers Viewed")
    sms_status = fields.Selection([
        ('outgoing', 'Outgoing'),
        ('sent', 'Sent'),
        ('received', 'Received'),
        ('exception', 'Delivery Failed'),
        ('cancel', 'Cancelled'),
        ('not_found', 'Not Found')])
    mail_status = fields.Selection([
        ('outgoing', 'Outgoing'),
        ('sent', 'Sent'),
        ('received', 'Received'),
        ('exception', 'Delivery Failed'),
        ('cancel', 'Cancelled')])
    dms_ro_number = fields.Many2one('ac.ars.allocation.data', 'RO Number')
    review = fields.Selection([
        ('0', '0'), ('1', '1'), ('2', '2'), ('3', '3'), ('4', '4'), ('5', '5')
    ], 'Customer Review', help='Customer Review')
    feedback = fields.Text('Feedback')

    @api.model_create_multi
    def create(self, vals_list):
        _logger.info("Executing create...")
        records = super(AcArsLiveStreaming, self).create(vals_list)
        for res in records:
            if not res.sms_status:
                sms_records = self.env['ac.ars.sms.record'].search([('url', 'ilike', res.name)], limit=1)
                if sms_records:
                    res.sms_status = sms_records.stage
            if not res.mail_status:
                mail_records = self.env['mail.mail'].search([('body_html', 'ilike', res.name)], limit=1)
                if mail_records:
                    res.mail_status = mail_records.state
            if res.company_id.area_id and res.company_id.region_id and res.company_id.city:
                res.city = res.company_id.city
                res.area = res.company_id.area_id.name
                res.region = res.company_id.region_id.name
        return records

    @api.model
    def finish_live_stream(self, token):
        _logger.info("Executing finish_live_stream...")
        live_id = self.env['ac.ars.live.streaming'].search([('name', '=', str(token))], limit=1, order='id desc')
        if live_id:
            result = live_id.write({'stream_end_time': fields.Datetime.now(), 'state': 'finished'})
            if self.env.company:
                self.ac_live_stream_server_create(live_id)
        else:
            events_id = self.env['calendar.event'].search([('token', '=', token)], limit=1)
            if events_id:
                sale_order_id = self.env['sale.order'].search([('id', '=', events_id.res_id)], limit=1)
                start_dt = events_id.start - timedelta(hours=5, minutes=30) if events_id.start else fields.Datetime.now()
                vals = {
                    'date': start_dt,
                    'name': token,
                    'stream_start_time': start_dt,
                    'vehicle_no': events_id.name,
                    'dms_ro_number': sale_order_id.dms_ro_number.id if sale_order_id else False,
                    'cust_name': sale_order_id.partner_id.name if sale_order_id else '',
                    'company_id': events_id.company_id.id,
                    'stream_end_time': fields.Datetime.now(),
                    'state': 'finished'
                }
                result = self.env['ac.ars.live.streaming'].create(vals)
                if self.env.company:
                    self.ac_live_stream_server_create(result)
        return True

    @api.depends('stream_end_time', 'stream_start_time')
    def _compute_time(self):
        _logger.info("Executing _compute_time...")
        for case in self:
            if case.stream_end_time and case.stream_start_time:
                stream_duration = case.stream_end_time - case.stream_start_time
                total_secs = stream_duration.total_seconds()
                hr, rem = divmod(total_secs, 3600)
                minute, sec = divmod(rem, 60)
                parts = []
                if hr >= 1:
                    parts.append(f"{int(hr)} hr")
                if minute >= 1 or hr >= 1:
                    parts.append(f"{int(minute)} min")
                parts.append(f"{int(sec)} sec")
                case.streaming_duration = " ".join(parts)
            else:
                case.streaming_duration = "0 sec"

    @api.depends('live_stream_ids.duration')
    def _compute_click_count(self):
        for case in self:
            case.click_count = len(case.live_stream_ids)

    @api.depends('live_stream_ids.duration')
    def _compute_views_duration(self):
        _logger.info("Executing _compute_views_duration...")
        for case in self:
            if case.live_stream_ids:
                totalSecs = 0
                for durations in case.live_stream_ids:
                    if durations.duration:
                        # duration is already a float in seconds
                        totalSecs += durations.duration
                hr, rem = divmod(totalSecs, 3600)
                minute, sec = divmod(rem, 60)
                parts = []
                if hr >= 1:
                    parts.append(f"{int(hr)} hr")
                if minute >= 1 or hr >= 1:
                    parts.append(f"{int(minute)} min")
                parts.append(f"{int(sec)} sec")
                case.views_duration = " ".join(parts)
            else:
                case.views_duration = '0 sec'

    def ac_live_stream_server_create(self, record):
        _logger.info("Executing ac_live_stream_server_create...")
        TIMEOUT, maindata = 30, []
        ip_address = self.company_id.server_ip or record.company_id.server_ip
        port = self.company_id.port or record.company_id.port
        dealer_code = self.company_id.dealer_code or record.company_id.dealer_code
        database, user, password = "ARS", "admin", "autochip@505"
        stream_record = [record.name, str(record.date), record.cust_name, str(record.stream_start_time),
                         str(record.stream_end_time), record.state, record.vehicle_no, record.sms_status,
                         record.mail_status]
        if record.live_stream_ids:
            for lines in record.live_stream_ids:
                stream_lines = [lines.session, str(lines.start_time), str(lines.end_time)]
                stream_record.append(stream_lines)
        maindata.append(stream_record)
        if ip_address and port and pscan(ip_address, port) and not record.retrive:
            hostname = f"{ip_address}:{port}"
            payload = {"db": str(database), "user": str(user), "password": str(password),
                       "dealer_code": str(dealer_code), "record": maindata}
            url = f"http://{hostname}/ac/server/live/stream/save"
            headers = {'Content-Type': 'application/json'}
            try:
                response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
                if response.status_code == 200:
                    resp_data = response.json()
                    status = resp_data.get('result', {}).get('status')
                    res = resp_data.get('result', {}).get('res')
                    if status == 200 and res:
                        record.write({'retrive': True, 'send_to_server': True})
            except Exception as error:
                _logger.error(f"Failed to send to server: {error}")

    @api.model
    def redirect_url_planner(self):
        _logger.info("Executing redirect_url_planner...")
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url') or ''
        sorturl = self.env['ir.config_parameter'].sudo().get_param('web.base.sorturl') or 'ars2.0'
        action = self.env.ref('ac_ars_cc_camera.action_live_stream_bay_planner', raise_if_not_found=False)
        if action:
            return f"{base_url.rstrip('/')}/{sorturl}/action-{action.id}"
        return f"{base_url.rstrip('/')}/{sorturl}/action-ac_ars_cc_camera.action_live_stream_bay_planner"


class AcArsLiveStreamingLine(models.Model):
    _name = 'ac.ars.live.streaming.line'
    _description = 'Live Streaming Line'

    externalid = fields.Char(string="External Id")
    line_stream_id = fields.Many2one('ac.ars.live.streaming')
    session = fields.Char(string="Session Id")
    start_time = fields.Datetime(string="Start Time")
    end_time = fields.Datetime(string="End Time")
    duration = fields.Float(string="Duration", compute='_compute_time')
    duration_formatted = fields.Char(string="Duration", compute='_compute_duration_formatted')

    @api.depends('duration')
    def _compute_duration_formatted(self):
        for case in self:
            if case.duration:
                total_secs = int(case.duration)
                parts = []
                days, remainder = divmod(total_secs, 86400)
                if days > 0:
                    parts.append(f"{days}d")
                hours, remainder = divmod(remainder, 3600)
                if hours > 0:
                    parts.append(f"{hours}h")
                minutes, seconds = divmod(remainder, 60)
                if minutes > 0:
                    parts.append(f"{minutes}m")
                if seconds > 0 or not parts:
                    parts.append(f"{seconds}s")
                case.duration_formatted = " ".join(parts)
            else:
                case.duration_formatted = "0s"

    @api.model_create_multi
    def create(self, vals_list):
        _logger.info("Executing create...")
        records = super(AcArsLiveStreamingLine, self).create(vals_list)
        for res in records:
            if res.line_stream_id:
                res.line_stream_id.is_viewing = True
            res.session = str(res.id)
        return records

    @api.depends('end_time', 'start_time')
    def _compute_time(self):
        _logger.info("Executing _compute_time...")
        for case in self:
            if case.start_time and case.end_time:
                duration = case.end_time - case.start_time
                case.duration = duration.total_seconds()
            else:
                case.duration = 0.0


class AcArsLiveStreamingSetting(models.Model):
    _name = 'ac.ars.live.streaming.settings'
    _inherit = 'mail.thread'
    _description = 'Live Streaming Settings'

    company_id = fields.Many2one('res.company', "Company")
    name = fields.Char("Dealer Code", related='company_id.dealer_code')
    ip_address = fields.Char(string="IP Address")
    port = fields.Integer(string="Port", default=8069)
    port_status = fields.Selection([('online', 'Online'), ('offline', 'Offline'), ('in_progress', 'In Progress')],
                                   compute='port_check', store=True)
    database = fields.Char(string="Database Name")
    user = fields.Char(string="User Name")
    password = fields.Char(string="Password")
    last_updated = fields.Datetime()
    updated_status = fields.Text()
    region_id = fields.Many2one('ac.ars.region.region', related='company_id.region_id')
    live_stream_ids = fields.One2many('ac.ars.camera.details', 'settings_id')
    server_status_ids = fields.One2many('ac.ars.live.stream.server.status', 'live_server_id')
    server_type = fields.Selection([('cloud', 'Cloud'), ('own_premise', 'Own Premise'), ('other', 'Other')])
    cust_name = fields.Char('Name')
    email = fields.Char('Email')
    users = fields.Many2many('res.users')
    server_status = fields.Selection([('active', 'Active'), ('inactive', 'Inactive'), ('expired', 'Expired')],
                                     default='inactive')
    ls_installation_status = fields.Selection([
        ('pending', 'Pending'),
        ('partially', 'Partially Completed'),
        ('completed', 'Completed')], default='pending')
    active = fields.Boolean('Active', default=True)
    active_from = fields.Date()
    renewal_date = fields.Date()
    expiry_date = fields.Date()
    is_consent_letter_received = fields.Boolean()
    is_rollout_completed = fields.Boolean()
    is_training_completed = fields.Boolean()
    status_message = fields.Text()
    edit_renewed_data = fields.Boolean()
    interval_number = fields.Integer(string='Renewed for', default=1)
    interval_type = fields.Selection([
        ('hours', 'Hours'),
        ('days', 'Days'),
        ('weeks', 'Weeks'),
        ('months', 'Months'),
        ('year', 'Year')],
        default='year', required=True)
    ls_total_count = fields.Integer(compute="_get_total_ls_count")
    region_attachment = fields.Binary(help="Region Streaming Attachment")
    dealer_attachment = fields.Binary(help="Dealer Streaming Attachment")
    dealer_detail_attachment = fields.Binary(help="Dealer Streaming Details Attachment")
    analysis_attachment = fields.Binary(help="Analysis Attachment")

    def _get_total_ls_count(self):
        _logger.info("Executing _get_total_ls_count...")
        for rec in self:
            rec.ls_total_count = self.env['ac.ars.live.streaming'].search_count([('company_id', '=', rec.company_id.id)])

    @api.onchange('server_type')
    def clould_ip_address(self):
        _logger.info("Executing clould_ip_address...")
        if self.server_type == 'cloud':
            url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
            # Extract domain without protocol
            url = url.split('//')[-1].split(':')[0]
            self.database = self._cr.dbname
            self.ip_address = url

    def sheduler_report(self):
        _logger.info("Executing sheduler_report...")
        live = self.search([])
        for obj in live:
            result = obj.call_report_data()
            obj.last_updated = fields.Datetime.now()
            obj.updated_status = result

    def scheduler_create_server_configuration(self):
        _logger.info("Executing scheduler_create_server_configuration...")
        ac_ars_live_streaming = self.env['ac.ars.live.streaming'].sudo().search([]).mapped('company_id.id')
        total_company = self.env['res.company'].search([('id', 'in', ac_ars_live_streaming)]).ids
        for company in total_company:
            live_stream = self.env['ac.ars.live.streaming.settings']
            stream = live_stream.search([('company_id', '=', company), ('active', 'in', [True, False])], limit=1)
            if not stream:
                live_stream.create({'company_id': company, 'server_type': 'cloud'})
            else:
                stream.write({'active': True})

    def port_check(self):
        _logger.info("Executing port_check...")
        for rec in self:
            if rec.ip_address:
                if pscan(rec.ip_address, rec.port):
                    rec.port_status = 'online'
                else:
                    rec.port_status = 'offline'
            else:
                rec.port_status = 'in_progress'

    def update_server_offline_status(self):
        _logger.info("Executing update_server_offline_status...")
        ss_obj = self.env['ac.ars.live.stream.server.status'].search(
            [('live_server_id', '=', self.id), ('port_status', '=', 'offline')], order='id desc', limit=1)
        if ss_obj:
            ss_obj.get_server_status()
        else:
            now = datetime.now()
            vals = {'live_server_id': self.id, 'name': now.strftime("%A"),
                    'port_status': 'offline',
                    'offline_datetime': fields.Datetime.now()}
            self.env['ac.ars.live.stream.server.status'].create(vals)
        return ss_obj

    def get_report_data(self):
        _logger.info("Executing get_report_data...")
        for rec in self:
            result = rec.call_report_data()
            rec.last_updated = fields.Datetime.now()
            rec.updated_status = str(result)

    def check_and_update_server_status(self):
        _logger.info("Executing check_and_update_server_status...")
        today = date.today()
        from_date = f"{today} 00:00:00"
        to_date = f"{today} 23:59:59"
        live_streaming = self.env['ac.ars.live.streaming']
        daily_report = self.env['ac.ars.live.stream.daily.report']

        for rec in self:
            if not rec.company_id:
                continue
            live_streaming_data = live_streaming.search([
                ('company_id', '=', rec.company_id.id),
                ('is_viewing', '=', True),
                ('date', '>=', from_date),
                ('date', '<=', to_date),
            ])
            total_seconds = 0.0
            for ls_rec in live_streaming_data:
                if ls_rec.live_stream_ids:
                    total_seconds += sum(line.duration or 0.0 for line in ls_rec.live_stream_ids)
                elif ls_rec.views_duration and ':' in str(ls_rec.views_duration):
                    try:
                        parts = str(ls_rec.views_duration).split(':')
                        total_seconds += int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
                    except Exception:
                        pass

            tot_hh, tot_rem = divmod(int(total_seconds), 3600)
            tot_mm, tot_ss = divmod(tot_rem, 60)
            tot_cus_viewed_time = f"{tot_hh:02d}:{tot_mm:02d}:{tot_ss:02d}" if total_seconds > 0 else "0"

            base_domain = [
                ('company_id', '=', rec.company_id.id),
                ('date', '>=', from_date),
                ('date', '<=', to_date),
            ]
            viewed_link = live_streaming.search_count(base_domain + [('is_viewing', '=', True)])
            not_viewed_link = live_streaming.search_count(base_domain + [('is_viewing', '=', False)])

            bay_planner = self.env['planner.calender'].search([
                ('resource_category.code', '=', 'BAY'),
                ('company_id', '=', rec.company_id.id),
            ])
            bay_name = bay_planner.member_ids.mapped('name')
            cam_ip = []
            for bay in bay_planner.member_ids:
                cam_ip.extend(bay.ip_address.ids)

            vals = {
                'date': today,
                'company_id': rec.company_id.id,
                'link_sent': viewed_link + not_viewed_link,
                'viewed_link': viewed_link,
                'not_viewed_link': not_viewed_link,
                'total_no_bay': len(bay_name),
                'tot_cus_viewed_time': tot_cus_viewed_time,
                'camera_ids': [(6, 0, cam_ip)],
            }
            existing_report = daily_report.search([
                ('company_id', '=', rec.company_id.id),
                ('date', '=', today),
            ], limit=1)
            if existing_report:
                existing_report.write(vals)
            else:
                daily_report.create(vals)

    def _parse_server_dt(self, val):
        if isinstance(val, datetime):
            return val
        if isinstance(val, str) and val:
            return datetime.strptime(val, DEFAULT_SERVER_DATETIME_FORMAT)
        return False

    def write_streaming_data(self, mainData, company):
        live_streaming = self.env['ac.ars.live.streaming']
        live_streaming_lines = self.env['ac.ars.live.streaming.line']
        result = "No Data"
        for linedata in mainData:
            api_token = str(linedata[0])
            live_stream = live_streaming.search([
                ('name', '=', api_token),
                ('company_id', '=', company),
            ], limit=1)
            if live_stream:
                stream_lines = len(linedata) - 9
                if live_stream.state == 'progress' and linedata[5] == 'finished' and linedata[4]:
                    end_dt = self._parse_server_dt(linedata[4])
                    if end_dt:
                        live_stream.write({'stream_end_time': end_dt, 'state': 'finished'})
                if len(live_stream.live_stream_ids) < stream_lines and live_stream.state == 'progress':
                    line_data = 9
                    while line_data < len(linedata):
                        ext_id = linedata[line_data][0]
                        stream_line = live_streaming_lines.search([
                            ('line_stream_id', '=', live_stream.id),
                            ('externalid', '=', ext_id),
                        ], limit=1)
                        if not stream_line:
                            line_vals = {
                                'externalid': ext_id,
                                'line_stream_id': live_stream.id,
                                'start_time': self._parse_server_dt(linedata[line_data][1]),
                            }
                            if len(linedata[line_data]) > 2 and linedata[line_data][2]:
                                line_vals['end_time'] = self._parse_server_dt(linedata[line_data][2])
                            live_streaming_lines.create(line_vals)
                        line_data += 1
                result = "Data Has been Updated"
            else:
                stream_lines = len(linedata)
                vals = {
                    'name': linedata[0],
                    'date': self._parse_server_dt(linedata[1]),
                    'cust_name': linedata[2],
                    'stream_start_time': self._parse_server_dt(linedata[3]),
                    'company_id': company,
                    'state': linedata[5],
                    'sms_status': linedata[7],
                    'mail_status': linedata[8],
                }
                if linedata[4]:
                    vals['stream_end_time'] = self._parse_server_dt(linedata[4])
                if linedata[6]:
                    vals['vehicle_no'] = linedata[6]
                stream = live_streaming.create(vals)
                if stream_lines > 9:
                    line_data = 9
                    while line_data < stream_lines:
                        lines = {
                            'line_stream_id': stream.id,
                            'externalid': linedata[line_data][0],
                            'start_time': self._parse_server_dt(linedata[line_data][1]),
                        }
                        if len(linedata[line_data]) > 2 and linedata[line_data][2]:
                            lines['end_time'] = self._parse_server_dt(linedata[line_data][2])
                        live_streaming_lines.create(lines)
                        line_data += 1
                result = "New Data Created"
        return result

    def create_write_cam(self, camDetails, settings_obj=None):
        obj = settings_obj if settings_obj else self
        if isinstance(obj, int):
            obj = self.browse(obj)
        existing_map = {cam.bay: cam for cam in obj.live_stream_ids}
        for cam in camDetails:
            bay_name = cam[0]
            cam_count = cam[1]
            if not bay_name or cam_count == 0:
                continue
            if bay_name in existing_map:
                if existing_map[bay_name].no_camera != cam_count:
                    existing_map[bay_name].write({'no_camera': cam_count})
            else:
                self.env['ac.ars.camera.details'].create({
                    'bay': bay_name,
                    'no_camera': cam_count,
                    'settings_id': obj.id,
                })

    def call_report_data(self):
        _logger.info("Executing call_report_data...")
        self.ensure_one()
        TIMEOUT = 20
        ip_address = self.ip_address
        database = self.database
        user = self.user
        password = self.password
        dealer_code = self.name
        company = self.company_id.id
        port = self.port
        status, message = 200, "Success"

        if self.server_type != 'cloud':
            if ip_address and pscan(ip_address, port):
                hostname = f"{ip_address}:{port}"
                payload = {
                    "db": str(database or ''),
                    "user": str(user or ''),
                    "password": str(password or ''),
                    "dealer_code": str(dealer_code or ''),
                }
                url = f"http://{hostname}/api/get_streaming_data"
                headers = {'Content-Type': 'application/json'}
                try:
                    response = requests.post(url, json=payload, headers=headers, timeout=TIMEOUT)
                    if response.text:
                        resp = json.loads(response.text)
                        if resp.get('result'):
                            mainData = resp['result'].get('maninData')
                            camDetails = resp['result'].get('CamDetails')
                            status = str(resp['result'].get('status', 200))
                            message = str(resp['result'].get('message', 'OK'))
                            if mainData:
                                self.write_streaming_data(mainData, company)
                            if camDetails:
                                self.create_write_cam(camDetails, self)
                        elif resp.get('error'):
                            err_data = resp['error'].get('data', {})
                            status = str(err_data.get('exception_type', 500))
                            message = str(err_data.get('message', 'Server Error'))
                        self.port_status = 'online'
                        ss_obj = self.env['ac.ars.live.stream.server.status'].search(
                            [('live_server_id', '=', self.id), ('port_status', '=', 'offline')],
                            order='id desc', limit=1)
                        if ss_obj:
                            ss_obj.write({
                                'port_status': 'online',
                                'last_online': fields.Datetime.now(),
                            })
                    else:
                        self.port_status = 'offline'
                        status, message = 200, "No data Found"
                except (
                    ValueError,
                    requests.exceptions.ConnectionError,
                    requests.exceptions.MissingSchema,
                    requests.exceptions.Timeout,
                    requests.exceptions.HTTPError,
                ) as error:
                    status = 404
                    message = str(error)
                self.check_and_update_server_status()
            else:
                self.update_server_offline_status()
                self.port_status = 'offline'
                status, message = 404, "Network Error"
        elif self.server_type == 'cloud':
            bay_planner = self.env['planner.calender'].search([
                ('resource_category.code', '=', 'BAY'),
                ('company_id', '=', self.company_id.id),
            ])
            first_record = self.env['ac.ars.live.streaming'].search(
                [('company_id', '=', self.company_id.id)], order='id asc', limit=1)
            if not self.active_from and first_record and first_record.date:
                first_date = first_record.date.date() if isinstance(first_record.date, datetime) else first_record.date
                self.active_from = first_date
                if not self.renewal_date:
                    self.renewal_date = first_date
            elif not first_record:
                self.active = False
                self.server_status = 'inactive'
                self.port_status = 'offline'
                return 500, "Not yet configured"

            if not self.expiry_date and self.renewal_date:
                base_date = self.renewal_date
                if self.interval_type == 'year':
                    self.expiry_date = base_date + relativedelta(years=int(self.interval_number))
                elif self.interval_type == 'months':
                    self.expiry_date = base_date + relativedelta(months=int(self.interval_number))
                elif self.interval_type == 'weeks':
                    self.expiry_date = base_date + timedelta(weeks=int(self.interval_number))
                elif self.interval_type in ('days', 'hours'):
                    self.expiry_date = base_date + timedelta(days=int(self.interval_number))

            camera_data = []
            if len(bay_planner) == 1:
                for bay in bay_planner.member_ids:
                    camera_data.append([bay.name, len(bay.ip_address)])
            else:
                for planner in bay_planner:
                    if planner.member_ids:
                        for bay in planner.member_ids:
                            camera_data.append([bay.name, len(bay.ip_address)])
                    else:
                        planner.unlink()

            if len(self.live_stream_ids) != len(camera_data):
                self.live_stream_ids.unlink()
                self.create_write_cam(camera_data, self)

            ls_count = self.env['ac.ars.live.streaming'].search_count([('company_id', '=', self.company_id.id)])
            if ls_count > 1:
                self.active = True
                self.ls_installation_status = 'partially'
                if self.expiry_date and self.expiry_date < fields.Date.today():
                    self.port_status = 'offline'
                    self.server_status = 'expired'
                else:
                    self.port_status = 'online'
                    self.server_status = 'active'
                self.is_rollout_completed = True
                if ls_count > 5:
                    self.is_training_completed = True
                    self.ls_installation_status = 'completed' if self.is_consent_letter_received else 'partially'
                status, message = 200, 'Cloud Server'
            elif ls_count == 0:
                self.server_status = 'inactive'
                self.active = False
                self.port_status = 'offline'
                status, message = 200, 'Cloud Server'
            else:
                self.server_status = 'inactive'
                self.active = True
                self.port_status = 'online'
                self.ls_installation_status = 'partially'
                status, message = 200, 'Cloud Server'

            self.check_and_update_server_status()
        return status, message


class AcArsCameraDetails(models.Model):
    _name = 'ac.ars.camera.details'
    _description = 'Camera Details'
    
    settings_id = fields.Many2one('ac.ars.live.streaming.settings')
    bay = fields.Char()
    no_camera = fields.Integer()
