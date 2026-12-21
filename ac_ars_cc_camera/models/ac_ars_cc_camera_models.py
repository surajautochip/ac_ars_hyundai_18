# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api, http
from datetime import datetime
import io
import base64
import random

_logger = logging.getLogger(__name__)

class ARSResource(models.Model):
    _inherit = 'resource.resource'
    
    ip_address = fields.Many2many('ac.ars.ip.camera', string="IP Address")

class AcArsTerritory(models.Model):
    _name = 'ac.ars.territory.territory'
    _description = 'Territory'
    _rec_name = 'manager'

    name = fields.Char()
    manager = fields.Many2one('res.users')
    email = fields.Char()
    re_code = fields.Char()

class ResCompany(models.Model):
    _inherit = "res.company"
    
    active = fields.Boolean(default=True)
    area_id = fields.Many2one('ac.ars.area.area')
    region_id = fields.Many2one('ac.ars.region.region')
    zone_id = fields.Many2one('ac.ars.zone.zone')
    tpsm_id = fields.Many2one('ac.ars.territory.territory')
    dealer_code = fields.Char(string="Dealer Code")
    is_server_config_done = fields.Boolean()
    is_status_config_done = fields.Boolean()
    yolo_stream_url = fields.Char(string="Yolo Stream URL")
    live_stream_url = fields.Char(string="Live Stream URL")
    server_ip = fields.Char(string="Server IP")
    port = fields.Char(string="Server Port")

class AcArsArea(models.Model):
    _name = 'ac.ars.area.area'
    _description = 'Area'
    
    name = fields.Char()

class AcArsZone(models.Model):
    _name = 'ac.ars.zone.zone'
    _description = 'Zone'
    
    name = fields.Char()

class AcArsRegion(models.Model):
    _name = 'ac.ars.region.region'
    _description = 'Region'
    _rec_name = 're_code'

    name = fields.Char()
    manager = fields.Many2one('res.users')
    zone_id = fields.Many2one('ac.ars.zone.zone')
    email = fields.Char()
    re_code = fields.Char()

    def send_server_status_email(self):
        _logger.info("Executing send_server_status_email...")
        if self.email:
            template_id = self.env.ref('ac_ars_cc_camera.server_status_list_email').id
            template = self.env['mail.template'].browse(template_id)
            template.send_mail(self.id, email_values={'email_to': self.email}, force_send=True)

    def get_dealership_detail(self):
        _logger.info("Executing get_dealership_detail...")
        data = []
        live_id = self.env['ac.ars.live.streaming.settings'].search([('port_status', '=', 'offline'), ('region_id', '=', self.id)])
        for ls in live_id:
            ss_obj = ls.server_status_ids.search(
                [('id', 'in', ls.server_status_ids.ids), ('port_status', '=', 'offline')], order='id desc', limit=1)
            if ss_obj:
                ls_data = [ls.name, ls.company_id.name, ss_obj.offline_datetime, ss_obj.duration]
                data.append(ls_data)
        return data

class ImLivechatChannel(models.Model):
    _inherit = "im_livechat.channel"

    company_id = fields.Many2one('res.company', "Company")

    @api.model
    def get_livechat_info_using_token(self, token):
        _logger.info("Executing get_livechat_info_using_token...")
        live_stream = self.env['ac.ars.live.stream.token'].sudo().search([('token', '=', token)], limit=1)
        events_id = live_stream.event_id or live_stream.plan_event_id
        sale_order_id = live_stream.sale_order_id
        if not sale_order_id and events_id and events_id.res_id:
            sale_order_id = self.env['sale.order'].sudo().browse(events_id.res_id).exists()
        company_id = live_stream.company_id or (events_id.company_id if events_id else False)
        username = (
            (live_stream.partner_id.name if live_stream.partner_id else False)
            or (sale_order_id.partner_id.name if sale_order_id and sale_order_id.partner_id else False)
            or 'Customer'
        )
        channel = (
            self.env['im_livechat.channel'].sudo().search([('company_id', '=', company_id.id)], limit=1)
            if company_id else self.env['im_livechat.channel']
        )
        info = {}
        info['available'] = bool(channel and len(channel.get_available_users()) > 0)
        server_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        info['server_url'] = server_url
        if info['available'] and live_stream and live_stream.state != 'invalid':
            info['options'] = self.sudo().get_channel_infos(channel.id)
            info['options']["default_username"] = username
        return info

    @api.model
    def get_mail_channel(self, livechat_channel_id, anonymous_name):
        _logger.info("Executing get_mail_channel...")
        users = self.sudo().browse(livechat_channel_id).get_available_users()
        if len(users) == 0:
            return False
        user = random.choice(users)
        operator_partner_id = user.partner_id.id
        channel_partner_to_add = [(4, operator_partner_id)]
        if self.env.user and self.env.user.active:  
            channel_partner_to_add.append((4, self.env.user.partner_id.id))
        
        # Odoo 18 discuss channel creation
        mail_channel = self.env["discuss.channel"].with_context(mail_create_nosubscribe=False).sudo().create({
            'channel_partner_ids': channel_partner_to_add,
            'livechat_channel_id': livechat_channel_id,
            'anonymous_name': anonymous_name,
            'channel_type': 'livechat',
            'name': ', '.join([anonymous_name, user.company_id.name]),
        })
        if hasattr(mail_channel, 'channel_info'):
            return mail_channel.sudo().with_context(im_livechat_operator_partner_id=operator_partner_id).channel_info()[0]
        return {'id': mail_channel.id, 'name': mail_channel.name}

class MailChannels(models.Model):
    _inherit = 'discuss.channel'

    def _channel_data(self):
        _logger.info("Executing _channel_data...")
        super_method = getattr(super(MailChannels, self), '_channel_data', None)
        channel_infos = super_method() if super_method else []
        if self.env.context.get('im_livechat_operator_partner_id'):
            partner = self.env['res.partner'].browse(self.env.context.get('im_livechat_operator_partner_id'))
            partner_name = (partner.id, partner.display_name)
            for channel_info in channel_infos:
                channel_info['operator_pid'] = partner_name

        channel_infos_dict = dict((c['id'], c) for c in channel_infos)
        for channel in self:
            if channel.anonymous_name:
                channel_infos_dict[channel.id]['anonymous_name'] = channel.anonymous_name
            if channel.channel_type == 'livechat':
                last_msg = self.env['mail.message'].search(
                    [("res_id", "=", channel.id), ("model", "=", "discuss.channel")],
                    limit=1
                )
                if last_msg:
                    channel_infos_dict[channel.id]['last_message_date'] = last_msg.date

        return list(channel_infos_dict.values())

class AcArsScheduleMail(models.Model):
    _name = "ac.ars.schedule.mail.settings"
    _description = "Scheduled Mail Settings"

    name = fields.Char(related='user_id.name')
    user_id = fields.Many2one('res.users', "User")
    email = fields.Char("Email Id")
    region_wise_report = fields.Boolean(help="Region Streaming Attachment")
    dealer_wise_report = fields.Boolean(help="Dealer Streaming Attachment")
    dealer_detail_wise_report = fields.Boolean(help="Dealer Streaming Details Attachment")
    analysis_wise_report = fields.Boolean(help="Analysis Attachment")
    date_time = fields.Datetime("Last Updated", help="Last Updated")
    region_id = fields.Many2many('ac.ars.region.region')
    subject = fields.Text()
    email_body = fields.Html()

    def generateAttachment(self, enc_data, file_name):
        _logger.info("Executing generateAttachment...")
        date_today = str(datetime.now().date())
        datas_fname = '{}_{}.xlsx'.format(file_name, date_today)
        try:
            attachment = self.env['ir.attachment'].create({
                'datas': enc_data,
                'type': 'binary',
                'res_model': 'mail.mail',
                'res_id': self.id,
                'name': datas_fname,
            })
        except ValueError:
            return False
        return attachment

    def _get_or_create_report_attachment(self, wizard_result, file_name):
        if isinstance(wizard_result, dict) and wizard_result.get('url') and '/web/content/' in wizard_result['url']:
            try:
                att_id = int(wizard_result['url'].split('/web/content/')[1].split('?')[0])
                attachment = self.env['ir.attachment'].browse(att_id).exists()
                if attachment:
                    return attachment
            except Exception as e:
                _logger.warning("Failed to parse report attachment from URL %s: %s", wizard_result.get('url'), e)
        if wizard_result:
            return self.generateAttachment(wizard_result, file_name)
        return False

    def cron_sheduler_send_mail(self):
        _logger.info("Executing cron_sheduler_send_mail...")
        sheduler_mail_ids = self.env['ac.ars.schedule.mail.settings'].search([])
        for record in sheduler_mail_ids:
            record.sheduler_send_mail()

    def sheduler_send_mail(self):
        _logger.info("Executing sheduler_send_mail...")
        mail_values = {
            'email_to': self.email,
            'subject': self.subject or 'Hyundai Live Streaming Scheduled Report',
            'body_html': self.email_body or '',
        }
        create_and_send_email = self.env['mail.mail'].create(mail_values)

        if self.analysis_wise_report:
            try:
                report_wiz = self.env['analysis.streaming.report'].create({})
                res = report_wiz.print_analysis_streaming_report()
                attachment = self._get_or_create_report_attachment(res, "Analysis_Streaming")
                if attachment:
                    create_and_send_email.write({'attachment_ids': [(4, attachment.id)]})
            except Exception as e:
                _logger.error("Failed to generate analysis report attachment: %s", e)

        if self.region_wise_report:
            try:
                report_wiz = self.env['region.streaming.report'].create({})
                for region in self.region_id:
                    company = self.user_id.company_id or self.env.company
                    file_name = f"{company.name}_{region.name}"
                    res = report_wiz.print_region_streaming_report(company, region)
                    attachment = self._get_or_create_report_attachment(res, file_name)
                    if attachment:
                        create_and_send_email.write({'attachment_ids': [(4, attachment.id)]})
            except Exception as e:
                _logger.error("Failed to generate region report attachment: %s", e)

        if self.dealer_wise_report:
            try:
                report_wiz = self.env['dealer.streaming.report'].create({})
                companies = self.user_id.company_ids or self.user_id.company_id or self.env.company
                for company in companies:
                    file_name = f"{company.name}_Dealer_Streaming"
                    res = report_wiz.print_dealer_streaming_report(company)
                    if not res:
                        error = f"Dear Sir/Madam \n\n{company.name} ({company.dealer_code or ''}) Server Is Down Please Check the Server"
                        create_and_send_email.write({'body_html': error})
                    else:
                        attachment = self._get_or_create_report_attachment(res, file_name)
                        if attachment:
                            create_and_send_email.write({'attachment_ids': [(4, attachment.id)]})
            except Exception as e:
                _logger.error("Failed to generate dealer report attachment: %s", e)

        if self.dealer_detail_wise_report:
            try:
                report_wiz = self.env['dealer.streaming.details.report'].create({})
                companies = self.user_id.company_ids or self.user_id.company_id or self.env.company
                for company in companies:
                    file_name = f"{company.name}_Dealer_Streaming_Details"
                    res = report_wiz.dealer_streaming_detail_report(company)
                    if not res:
                        error = f"Dear Sir/Madam \n\n{company.name} ({company.dealer_code or ''}) Server Is Down Please Check the Server"
                        create_and_send_email.write({'body_html': error})
                    else:
                        attachment = self._get_or_create_report_attachment(res, file_name)
                        if attachment:
                            create_and_send_email.write({'attachment_ids': [(4, attachment.id)]})
            except Exception as e:
                _logger.error("Failed to generate dealer details report attachment: %s", e)

        create_and_send_email.send()
