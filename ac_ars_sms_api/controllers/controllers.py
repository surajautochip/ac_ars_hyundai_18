# -*- coding: utf-8 -*-
import logging
from odoo import http

_logger = logging.getLogger(__name__)


class Front_Home_Inherit(http.Controller):
    # Legacy commented route preserved for reference
    def calendar_event_insert(self, tasks=None, order_id=None, timesheet_ids=None, name=None):
        _logger.info("Executing calendar_event_insert...")
        return True
