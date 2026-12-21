from odoo import models, fields


class ResCompany(models.Model):
    _inherit = 'res.company'

    bg_image = fields.Binary(
        string="Login Background Image", 
        help="To avoid stretching and maintain a high-quality look, we recommend uploading an image with a resolution of 1920x1080 pixels (16:9 aspect ratio)."
    )
    bg_video = fields.Binary(
        string="Login Background Video",
        attachment=True,
        help="Upload an MP4 or WebM video (recommended: 1080p, web-optimized, muted). If uploaded, this video will play in the background behind the login box."
    )
    bg_video_filename = fields.Char(string="Video Filename")
