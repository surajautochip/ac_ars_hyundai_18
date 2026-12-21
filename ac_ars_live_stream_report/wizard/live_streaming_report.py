# -*- coding: utf-8 -*-
import io
import base64
import calendar
from datetime import date
import xlsxwriter
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class LiveStreamingReportWizard(models.TransientModel):
    _name = 'live.stream.report'
    _description = 'Live Streaming SQL Report'

    from_date = fields.Date(required=False)
    to_date = fields.Date(required=False)
    company_id = fields.Many2one('res.company', string='Dealer', required=False)
    user_id = fields.Many2one('res.users', 'User', default=lambda self: self.env.user)
    dealer_count = fields.Integer('Total Number of Dealership', compute='_compute_dealer_count')
    expected_ls_per_date = fields.Integer(default=3)
    period_type = fields.Selection([
        ('date', 'Custom Date'),
        ('month', 'Monthly'),
        ('quarter', 'Quarterly'),
        ('year', 'Annual'),
    ], default='month', required=True)

    @api.depends('company_id')
    def _compute_dealer_count(self):
        dealers = self.env['ac.ars.live.streaming'].sudo().search([]).mapped('company_id')
        count = len(dealers.filtered(lambda c: c.active is not False))
        for rec in self:
            rec.dealer_count = count

    def _year_selection(self):
        current_year = fields.Date.from_string(fields.Date.today()).year
        return [(str(y), str(y)) for y in range(current_year - 5, current_year + 1)]

    year = fields.Selection(
        selection=_year_selection,
        string='Year',
        required=True,
        default=lambda self: str(fields.Date.from_string(fields.Date.today()).year)
    )

    month = fields.Selection([
        ('1', 'January'), ('2', 'February'), ('3', 'March'),
        ('4', 'April'), ('5', 'May'), ('6', 'June'),
        ('7', 'July'), ('8', 'August'), ('9', 'September'),
        ('10', 'October'), ('11', 'November'), ('12', 'December'),
    ], string='Month')

    quarter = fields.Selection([
        ('1', 'Q1 (Jan–Mar)'),
        ('2', 'Q2 (Apr–Jun)'),
        ('3', 'Q3 (Jul–Sep)'),
        ('4', 'Q4 (Oct–Dec)'),
    ], string='Quarter')

    def _get_date_range(self):
        year = int(self.year) if self.year else date.today().year

        if self.period_type == 'month':
            if not self.month:
                raise UserError(_("Please select Month"))
            month = int(self.month)
            last_day = calendar.monthrange(year, month)[1]
            return date(year, month, 1), date(year, month, last_day)

        if self.period_type == 'quarter':
            if not self.quarter:
                raise UserError(_("Please select Quarter"))
            q = int(self.quarter)
            start_month = (q - 1) * 3 + 1
            end_month = start_month + 2
            last_day = calendar.monthrange(year, end_month)[1]
            return date(year, start_month, 1), date(year, end_month, last_day)

        if self.period_type == 'year':
            return date(year, 1, 1), date(year, 12, 31)

        if not self.from_date or not self.to_date:
            raise UserError(_("Please select From and To dates"))

        return self.from_date, self.to_date

    def action_export_excel(self):
        from_date, to_date = self._get_date_range()
        params = {
            'from_date': from_date,
            'to_date': to_date,
        }
        dealer_filter = ""
        if self.company_id:
            dealer_filter = "AND c.id = %(company_id)s"
            params['company_id'] = self.company_id.id

        sql = f"""
            WITH bay_count_cte AS (
                SELECT
                    pc.company_id,
                    COUNT(DISTINCT rr.id) AS bay_count,
                    COUNT(DISTINCT cam.ac_ars_ip_camera_id) AS cam_count
                FROM resource_resource rr
                JOIN resource_category rsc 
                    ON rr.resource_category = rsc.id
                    AND rsc.code = 'BAY'
                JOIN planner_calender pc 
                    ON rr.planner_calender_id = pc.id
                LEFT JOIN ac_ars_ip_camera_resource_resource_rel cam 
                    ON rr.id = cam.resource_resource_id
                WHERE cam.ac_ars_ip_camera_id IS NOT NULL and rr.active = true
                GROUP BY pc.company_id
            ),
            latest_cam AS (
                SELECT camera_id, company_id, cam_status,
                       ROW_NUMBER() OVER (PARTITION BY camera_id ORDER BY create_date DESC) as rn
                FROM ac_ars_camera_records
            ),
            cam_offline_days_cte AS (
                SELECT
                    cam.company_id,
                    ROUND(
                        COALESCE(SUM(
                            CASE
                                WHEN exp.port_status = 'offline' AND exp.offline_datetime IS NOT NULL THEN
                                    EXTRACT(EPOCH FROM (COALESCE(exp.last_online, NOW()) - exp.offline_datetime)) / 86400.0
                                ELSE 0
                            END
                        ), 0)::numeric,
                        2
                    ) AS offline_days
                FROM ac_ars_ip_camera_exp exp
                JOIN ac_ars_ip_camera cam ON cam.id = exp.ip_cam_id
                GROUP BY cam.company_id
            ),
            camera_status_cte AS (
                SELECT
                    lc.company_id,
                    COUNT(DISTINCT CASE WHEN lc.cam_status = 'online' THEN lc.camera_id END) AS online_cam_count,
                    COUNT(DISTINCT CASE WHEN lc.cam_status = 'offline' THEN lc.camera_id END) AS offline_cam_count,
                    COUNT(DISTINCT CASE WHEN lc.cam_status NOT IN ('online', 'offline') OR lc.cam_status IS NULL THEN lc.camera_id END) AS unknown_cam_count,
                    CASE
                        WHEN COALESCE(cod.offline_days, 0) > 0 THEN cod.offline_days::text
                        ELSE '-'
                    END AS offline_duration,
                    '-' AS unknown_duration
                FROM latest_cam lc
                LEFT JOIN cam_offline_days_cte cod ON cod.company_id = lc.company_id
                WHERE lc.rn = 1
                GROUP BY lc.company_id, cod.offline_days
            ),
            onboard_date_cte AS (
                SELECT 
                    company_id, 
                    MIN(date) AS onboard_date
                FROM ac_ars_live_streaming
                GROUP BY company_id
            ),
            lsln_duration AS (
                SELECT
                    lsl.line_stream_id,
                    EXTRACT(EPOCH FROM (lsl.end_time - lsl.start_time)) AS duration_secs
                FROM ac_ars_live_streaming_line lsl
                JOIN ac_ars_live_streaming ls
                    ON lsl.line_stream_id = ls.id
                WHERE lsl.start_time IS NOT NULL
                  AND lsl.end_time IS NOT NULL
                  AND ls.date >= %(from_date)s
                  AND ls.date < (%(to_date)s::date + INTERVAL '1 day')
            ),
            live_stream_summary AS (
                SELECT
                    ls.company_id,
                    COUNT(DISTINCT ls.id) AS total_streams,
                    COUNT(DISTINCT ls.id) FILTER (WHERE ls.sms_status IN ('sent', 'received')) AS ls_rec_sms,
                    COUNT(DISTINCT ls.id) FILTER (WHERE ls.mail_status IN ('sent', 'received')) AS ls_rec_email,
                    COUNT(DISTINCT ls.id) FILTER (WHERE ls.is_viewing = TRUE) AS ls_cv_record,
                    COUNT(DISTINCT ls.id) FILTER (WHERE ls.is_viewing = FALSE) AS ls_cnv_record,
                    COUNT(lsln_duration.line_stream_id) AS click_count,
                    CONCAT(
                        FLOOR(COALESCE(SUM(lsln_duration.duration_secs), 0)::numeric / 3600), ' hr, ',
                        FLOOR(MOD(COALESCE(SUM(lsln_duration.duration_secs), 0)::numeric, 3600) / 60), ' mnt, ',
                        FLOOR(MOD(COALESCE(SUM(lsln_duration.duration_secs), 0)::numeric, 60)), ' sec'
                    ) AS total_views_duration
                FROM ac_ars_live_streaming ls
                LEFT JOIN lsln_duration
                       ON lsln_duration.line_stream_id = ls.id
                WHERE ls.date >= %(from_date)s
                  AND ls.date < (%(to_date)s::date + INTERVAL '1 day')
                GROUP BY ls.company_id
            )
            SELECT 
                c.dealer_code,
                c.name AS dealer_name,
                zo.name AS zone,
                rg.name AS region, 
                DATE(odc.onboard_date) AS onboard_date,
                COALESCE(bcc.bay_count, 0) AS bay_count,
                COALESCE(bcc.cam_count, 0) AS cam_count,
                COALESCE(csc.online_cam_count, 0) AS online_cam_count,
                COALESCE(csc.offline_cam_count, 0) AS offline_cam_count,
                COALESCE(csc.unknown_cam_count, 0) AS unknown_cam_count,
                COALESCE(csc.offline_duration, '-') AS offline_duration,
                COALESCE(csc.unknown_duration, '-') AS unknown_duration,
                COALESCE(lsr_sum.total_streams, 0) AS total_streams,
                COALESCE(lsr_sum.ls_rec_sms, 0) AS ls_rec_sms,
                COALESCE(lsr_sum.ls_rec_email, 0) AS ls_rec_email,
                COALESCE(lsr_sum.ls_cv_record, 0) AS ls_cv_record,
                COALESCE(lsr_sum.ls_cnv_record, 0) AS ls_cnv_record,
                COALESCE(lsr_sum.click_count, 0) AS click_count,
                COALESCE(lsr_sum.total_views_duration, '0 hr, 0 mnt, 0 sec') AS total_views_duration
            FROM res_company c
            LEFT JOIN ac_ars_region_region rg ON c.region_id = rg.id
            LEFT JOIN ac_ars_zone_zone zo ON c.zone_id = zo.id
            LEFT JOIN bay_count_cte bcc ON c.id = bcc.company_id
            LEFT JOIN camera_status_cte csc ON c.id = csc.company_id
            LEFT JOIN onboard_date_cte odc ON c.id = odc.company_id
            LEFT JOIN live_stream_summary lsr_sum ON c.id = lsr_sum.company_id
            WHERE c.id IN (SELECT DISTINCT company_id FROM ac_ars_live_streaming WHERE company_id IS NOT NULL) {dealer_filter}
            ORDER BY lsr_sum.total_streams DESC NULLS LAST
        """

        self.env.cr.execute(sql, params)
        rows = self.env.cr.fetchall()
        cols = [d[0] for d in self.env.cr.description]

        if not rows:
            raise UserError(_("No live streaming records found for the selected period."))

        column_mapping = {
            'dealer_code': 'W/S Code',
            'region': 'Region',
            'zone': 'Zone',
            'dealer_name': 'Dealer Name',
            'bay_count': 'No. Of Bays with Camera',
            'cam_count': 'Total Number of Camera',
            'online_cam_count': 'No. of Cameras Online',
            'offline_cam_count': 'No. of Camera Offline',
            'unknown_cam_count': 'No. of Camera (Non-Operational/unknown)',
            'offline_duration': 'No. of Days Camera has been offline',
            'unknown_duration': 'No. of Days Camera has under Unknown category',
            'total_streams': 'Total Cars Loaded in LS Bay',
            'ls_rec_sms': 'Total SMS Link Sent',
            'ls_rec_email': 'Total E-mail Sent',
            'ls_cv_record': 'Total Customer Viewed Link',
            'ls_cnv_record': 'Total Customer Not Viewed Link',
            'click_count': 'Customer Clicks',
            'total_views_duration': 'Total Duration of Live Streaming (Hrs)',
            'onboard_date': 'Rollout Completion Date'
        }

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        worksheet = workbook.add_worksheet('Live Streaming Report')
        
        # Header formatting with Hyundai Blue background
        header_format = workbook.add_format({
            'bold': True,
            'bg_color': '#002C5F',
            'font_color': '#ffffff',
            'align': 'center',
            'valign': 'vcenter',
            'border': 1
        })
        cell_format = workbook.add_format({
            'align': 'left',
            'valign': 'vcenter',
            'border': 1
        })
        number_format = workbook.add_format({
            'align': 'right',
            'valign': 'vcenter',
            'border': 1
        })

        headers = ['Sl No'] + [column_mapping.get(c, c) for c in cols]
        for i, h in enumerate(headers):
            worksheet.write(0, i, h, header_format)

        for row_num, row_data in enumerate(rows, 1):
            worksheet.write(row_num, 0, row_num, number_format)
            for col_num, cell_data in enumerate(row_data, 1):
                if hasattr(cell_data, 'strftime'):
                    cell_data = cell_data.strftime('%Y-%m-%d')
                if isinstance(cell_data, (int, float)):
                    worksheet.write(row_num, col_num, cell_data, number_format)
                else:
                    worksheet.write(row_num, col_num, cell_data or '-', cell_format)

        worksheet.autofit()
        workbook.close()
        output.seek(0)
        
        attachment = self.env['ir.attachment'].sudo().create({
            'name': f'Hyundai_LS_Report_{str(from_date)}_to_{str(to_date)}.xlsx',
            'datas': base64.b64encode(output.read()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name,
            'res_id': self.id
        })

        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self'
        }
