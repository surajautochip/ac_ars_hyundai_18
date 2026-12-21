# -*- coding: utf-8 -*-
import io
import base64
import calendar
from datetime import date
import xlsxwriter
from odoo import models, fields, _
from odoo.exceptions import UserError


class LiveStreamFeedbackReportWizard(models.TransientModel):
    _name = 'live.stream.feedback.report'
    _description = 'Live Streaming Feedback Report'

    from_date = fields.Date(string='From Date', required=False)
    to_date = fields.Date(string='To Date', required=False)
    user_id = fields.Many2one('res.users', string='User', default=lambda self: self.env.user)
    period_type = fields.Selection([
        ('date', 'Custom Date'),
        ('month', 'Monthly'),
        ('quarter', 'Quarterly'),
        ('year', 'Annual'),
    ], string='Period Type', default='month', required=True)

    def _year_selection(self):
        current_year = fields.Date.from_string(fields.Date.today()).year
        return [(str(y), str(y)) for y in range(current_year - 5, current_year + 1)]

    year = fields.Selection(
        selection=_year_selection,
        string='Year',
        required=True,
        default=lambda self: str(fields.Date.from_string(fields.Date.today()).year),
    )

    month = fields.Selection([
        ('1', 'January'), ('2', 'February'), ('3', 'March'),
        ('4', 'April'), ('5', 'May'), ('6', 'June'),
        ('7', 'July'), ('8', 'August'), ('9', 'September'),
        ('10', 'October'), ('11', 'November'), ('12', 'December'),
    ], string='Month', default=lambda self: str(date.today().month))

    quarter = fields.Selection([
        ('1', 'Q1 (Jan-Mar)'),
        ('2', 'Q2 (Apr-Jun)'),
        ('3', 'Q3 (Jul-Sep)'),
        ('4', 'Q4 (Oct-Dec)'),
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
        if self.from_date > self.to_date:
            raise UserError(_("From Date cannot be greater than To Date"))

        return self.from_date, self.to_date

    def _fetch_feedback_rows(self, from_date, to_date):
        user_rec = self.env.user.sudo()
        tz_name = (
            user_rec.tz
            if (user_rec.tz and user_rec.id != 1)
            else 'Asia/Kolkata'
        )
        params = {
            'from_date': from_date,
            'to_date': to_date,
            'tz': tz_name,
        }

        sql = """
            WITH line_summary AS (
                SELECT
                    ln.line_stream_id,
                    MIN(ln.start_time) FILTER (WHERE ln.start_time IS NOT NULL) AS first_view_time,
                    COALESCE(
                        SUM(EXTRACT(EPOCH FROM (ln.end_time - ln.start_time)))
                        FILTER (WHERE ln.start_time IS NOT NULL AND ln.end_time IS NOT NULL AND ln.end_time >= ln.start_time),
                        0
                    ) AS total_view_secs
                FROM ac_ars_live_streaming_line ln
                GROUP BY ln.line_stream_id
            )
            SELECT
                COALESCE(reg.name, '') AS region,
                COALESCE(rc.name, '') AS dealer_name,
                COALESCE(rc.dealer_code, '') AS dealer_code,
                COALESCE(rp.city, l.city, '') AS location,
                COALESCE(l.vehicle_no, '') AS regd_no,
                COALESCE(to_char((l.date AT TIME ZONE 'UTC') AT TIME ZONE %(tz)s, 'DD-MM-YYYY'), '') AS stream_date,
                COALESCE(l.cust_name, '') AS customer_name,
                COALESCE(to_char((l.stream_start_time AT TIME ZONE 'UTC') AT TIME ZONE %(tz)s, 'HH12:MI:SS AM'), '') AS tech_start_time,
                COALESCE(to_char((l.stream_end_time AT TIME ZONE 'UTC') AT TIME ZONE %(tz)s, 'HH12:MI:SS AM'), '') AS tech_end_time,
                COALESCE(to_char((lsum.first_view_time AT TIME ZONE 'UTC') AT TIME ZONE %(tz)s, 'HH12:MI:SS'), '00:00:00') AS customer_viewed_time,
                CONCAT(
                    FLOOR(COALESCE(lsum.total_view_secs, 0)::numeric / 3600), ':',
                    LPAD(FLOOR(MOD(COALESCE(lsum.total_view_secs, 0)::numeric, 3600) / 60)::text, 2, '0'), ':',
                    LPAD(FLOOR(MOD(COALESCE(lsum.total_view_secs, 0)::numeric, 60))::text, 2, '0')
                ) AS customer_browsing_time,
                CASE
                    WHEN l.review IS NULL OR l.review = '' THEN '0 Star'
                    ELSE l.review || ' Star'
                END AS customer_review,
                COALESCE(l.feedback, '') AS feedback
            FROM ac_ars_live_streaming l
            LEFT JOIN res_company rc ON rc.id = l.company_id
            LEFT JOIN ac_ars_region_region reg ON reg.id = rc.region_id
            LEFT JOIN res_partner rp ON rp.id = rc.partner_id
            LEFT JOIN line_summary lsum ON lsum.line_stream_id = l.id
            WHERE ((l.date AT TIME ZONE 'UTC') AT TIME ZONE %(tz)s)::date >= %(from_date)s
              AND ((l.date AT TIME ZONE 'UTC') AT TIME ZONE %(tz)s)::date <= %(to_date)s
            ORDER BY reg.name NULLS LAST, rc.name NULLS LAST, l.date ASC, l.stream_start_time ASC, l.id ASC
        """
        self.sudo().env.cr.execute(sql, params)
        return self.sudo().env.cr.fetchall()

    def action_export_excel(self):
        self.ensure_one()
        from_date, to_date = self.sudo()._get_date_range()
        rows = self.sudo()._fetch_feedback_rows(from_date, to_date)

        if not rows:
            raise UserError(_("No live streaming feedback records found for the selected period."))

        headers = [
            'Sl no',
            'Region',
            'Dealer Name',
            'Dealer Code',
            'Location',
            'Regd. No',
            'Date',
            'Customer name',
            'Technician Start time',
            'Technician End time',
            'Customer Viewed time',
            'Customer Browsing time',
            'Customer Review',
            'Feedback',
        ]

        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})
        worksheet = workbook.add_worksheet('Feedback Report')

        header_format = workbook.add_format({
            'bold': True,
            'bg_color': '#002C5F',
            'font_color': '#ffffff',
            'align': 'center',
            'valign': 'vcenter',
            'border': 1,
        })
        text_format = workbook.add_format({
            'align': 'left',
            'valign': 'vcenter',
            'border': 1,
        })
        center_format = workbook.add_format({
            'align': 'center',
            'valign': 'vcenter',
            'border': 1,
        })
        number_format = workbook.add_format({
            'align': 'right',
            'valign': 'vcenter',
            'border': 1,
        })

        for col_idx, heading in enumerate(headers):
            worksheet.write(0, col_idx, heading, header_format)

        center_cols = {3, 6, 8, 9, 10, 11, 12}

        for row_idx, row_data in enumerate(rows, 1):
            worksheet.write(row_idx, 0, row_idx, number_format)
            for col_idx, value in enumerate(row_data, 1):
                cell_fmt = center_format if col_idx in center_cols else text_format
                worksheet.write(row_idx, col_idx, value if value not in (None, '') else '', cell_fmt)

        worksheet.autofit()
        workbook.close()
        output.seek(0)

        attachment = self.env['ir.attachment'].sudo().create({
            'name': f'Hyundai_Feedback_Report_{from_date}_to_{to_date}.xlsx',
            'datas': base64.b64encode(output.read()),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name,
            'res_id': self.id,
        })

        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }
