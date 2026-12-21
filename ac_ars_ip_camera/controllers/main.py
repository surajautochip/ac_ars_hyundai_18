import json
from odoo import fields, http
from odoo.tools import html_escape
from odoo.http import request
from hikvisionapi import Client
import os
import random

import logging

_logger = logging.getLogger(__name__)


class ip_camera_details(http.Controller):
    @http.route('/ip_camera/data', type='json', auth='public', methods=['POST'], website=True, csrf=False)
    def ip_camera_details(self, **kw):
        _logger.info("Executing ip_camera_details...")
        datas = []
        cam_data = []
        cam_records = request.env['ac.ars.camera.records'].sudo().search([('status', '=', 'recording')])
        recored_cam = request.env['ac.ars.camera.records'].sudo().search([('status', '=', 'processing')])
        if cam_records:
            for cam_record in cam_records:
                datas.append(cam_record.save_record())
                _logger.info(datas)
        if recored_cam:
            for record in recored_cam:
                cam_data.append(record.id)
        return datas, cam_data


class ip_camera_stop(http.Controller):
    @http.route('/ip_camera/stop', type='json', auth='public', methods=['POST'], website=True, csrf=False)
    def ip_camera_stop(self, **kw):
        _logger.info("Executing ip_camera_stop...")
        cam_data = []
        _logger.info(request.get_json_data())
        recored_cam = request.env['ac.ars.camera.records'].sudo().search([('status', '=', 'processing')])
        for rec_cam in recored_cam:
            cam_data.append(rec_cam.id)
            rec_cam.status = 'recorded'
        return cam_data


class ip_camera_start(http.Controller):
    @http.route('/ip_camera/start', type='json', auth='public', methods=['POST'], website=True, csrf=False)
    def ip_camera_start(self, **kw):
        _logger.info("Executing ip_camera_start...")
        _logger.info(request.get_json_data())

    @http.route('/ip_camera/status', type='json', auth='public', methods=['POST'], website=True, csrf=False)
    def ip_camera_details(self, order_id, **kw):
        _logger.info("Executing ip_camera_details...")
        res = {}
        order = request.env['sale.order'].sudo().browse(int(str(order_id).strip()))
        cameras = order.bay_id.ip_address if (order.exists() and hasattr(order, 'bay_id') and order.bay_id) else []
        for camera in cameras:
            if camera.get_rtsp_url() and camera.test_connection():
                res.update({'status': True})
            elif 'status' in res and res['status']:
                res.update({'status': False,
                            'message': 'One camera could not able to access! Do you want to retry?'})
            else:
                res.update({'status': False,
                            'message': 'Camera could not able to access! Do you want to retry?'})
        return res

    @http.route('/api/camera/status', type='json', auth='public', methods=['POST'], csrf=False)
    def camera_status_update(self, **kwargs):
        try:
            data = request.get_json_data() or {}
        except Exception:
            data = {}

        camera_ip = data.get("camera_ip")
        camera_rtsp_port = data.get("camera_rtsp_port")
        event_status = data.get("event_status")

        if not camera_ip:
            return {
                "code": 400,
                "status": "error",
                "message": "camera_ip is required"
            }

        domain = []
        if camera_rtsp_port:
            domain = ['|', ('http_port', '=', str(camera_rtsp_port)), ('rstp_port', '=', str(camera_rtsp_port))]
        candidates = request.env['ac.ars.ip.camera'].sudo().search(domain)
        camera = False
        for cand in candidates:
            decrypted_ip = cand._decrypt_password(cand.name) if cand.name else False
            if decrypted_ip == camera_ip or cand.name == camera_ip:
                camera = cand
                break

        if not camera:
            return {
                "code": 404,
                "status": "error",
                "message": "Camera not found"
            }

        exp_env = request.env['ac.ars.ip.camera.exp'].sudo()
        today = fields.Date.today()
        now_dt = fields.Datetime.now()
        if event_status == "RESOLVED":
            open_offline = exp_env.search(
                [('ip_cam_id', '=', camera.id), ('port_status', '=', 'offline')],
                order='id desc', limit=1
            )
            if open_offline:
                open_offline.write({
                    'port_status': 'online',
                    'last_online': now_dt,
                })
        elif event_status == "PROBLEM":
            open_offline = exp_env.search(
                [('ip_cam_id', '=', camera.id), ('port_status', '=', 'offline')],
                order='id desc', limit=1
            )
            if not open_offline:
                exp_env.create({
                    'ip_cam_id': camera.id,
                    'name': now_dt.strftime("%A"),
                    'port_status': 'offline',
                    'email_send_date': today,
                    'offline_datetime': now_dt,
                })

        return {
            "code": 200,
            "status": "success",
            "message": "Camera status updated"
        }

