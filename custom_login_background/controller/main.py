import base64
from odoo.http import Controller, request, route
from odoo.addons.web.controllers.binary import Binary
from odoo.tools.misc import file_path
from odoo import http


class DasboardBackground(Controller):

    @route(['/dashboard'], type='http', auth="public")
    def dashboard(self, **post):
        company = request.env.company or request.env.user.company_id
        if not company or not company.bg_image:
            company = request.env['res.company'].sudo().search([('bg_image', '!=', False)], limit=1)

        if company and company.bg_image:
            image = base64.b64decode(company.bg_image)
            return request.make_response(
                image, [
                    ('Content-Type', 'image/png'),
                    ('Cache-Control', 'public, max-age=86400, immutable'),
                ])
        return request.not_found()

    @route(['/dashboard/video'], type='http', auth="public")
    def dashboard_video(self, **post):
        company = request.env.company or request.env.user.company_id
        if not company or not company.bg_video:
            company = request.env['res.company'].sudo().search([('bg_video', '!=', False)], limit=1)

        if company and company.bg_video:
            try:
                stream = request.env['ir.binary'].sudo()._get_stream_from(
                    company.sudo(),
                    field='bg_video',
                    filename=company.bg_video_filename or 'background_video.mp4',
                    mimetype=None
                )
                response = stream.get_response()
                # Add caching headers for smooth production loading
                response.headers['Cache-Control'] = 'public, max-age=86400, immutable'
                response.headers['Accept-Ranges'] = 'bytes'
                response.headers['Vary'] = 'Accept-Encoding'
                return response
            except Exception:
                video_data = base64.b64decode(company.bg_video)
                mimetype = 'video/mp4'
                if company.bg_video_filename:
                    fn = company.bg_video_filename.lower()
                    if fn.endswith('.webm'):
                        mimetype = 'video/webm'
                    elif fn.endswith('.ogg'):
                        mimetype = 'video/ogg'

                return request.make_response(
                    video_data,
                    [
                        ('Content-Type', mimetype),
                        ('Content-Length', str(len(video_data))),
                        ('Cache-Control', 'public, max-age=86400, immutable'),
                        ('Accept-Ranges', 'bytes'),
                        ('Vary', 'Accept-Encoding'),
                    ]
                )
        return request.not_found()


class HyundaiBinary(Binary):

    @http.route(['/web/binary/company_logo', '/logo', '/logo.png'], type='http', auth="none", cors="*")
    def company_logo(self, dbname=None, **kw):
        response = super().company_logo(dbname=dbname, **kw)
        try:
            cl = response.headers.get('Content-Length')
            if cl in ['2901', '3261'] or response.status_code != 200:
                hyundai_logo_path = file_path('custom_login_background/static/src/img/hyundai_logo.svg')
                return http.Stream.from_path(hyundai_logo_path).get_response()
        except Exception:
            pass
        return response
