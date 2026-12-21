# -*- coding: utf-8 -*-
import logging
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)


class ArsDataRetention(models.Model):
    _name = 'ars.data.retention'
    _description = 'ARS Data Retention Configuration'
    _rec_name = 'name'

    name = fields.Char(
        string='Name',
        compute='_compute_name',
        store=True,
    )
    model_id = fields.Many2one(
        'ir.model',
        string='Model',
        required=True,
        ondelete='cascade',
        help='Model/table whose old records must be processed.',
    )
    model_name = fields.Char(
        string='Technical Model',
        related='model_id.model',
        store=True,
        readonly=True,
    )
    age = fields.Float(
        string='Years',
        required=True,
        default=3,
        digits=(16, 0),
        help='Whole years in the retention period.',
    )
    age_months = fields.Selection(
        selection=[(str(value), str(value)) for value in range(12)],
        string='Months',
        required=True,
        default='0',
        help='Additional months in the retention period.',
    )
    age_days = fields.Selection(
        selection=[(str(value), str(value)) for value in range(32)],
        string='Days',
        required=True,
        default='0',
        help='Additional days in the retention period.',
    )
    field_ids = fields.Many2many(
        'ir.model.fields',
        'ars_data_retention_field_rel',
        'retention_id',
        'field_id',
        string='Fields',
        required=True,
        help='Fields from the selected model whose values will be anonymized.',
    )
    archive_record = fields.Boolean(
        string='Active',
        default=False,
        help='If enabled, matching records will also be archived when the selected model has an active field.',
    )
    delete_record = fields.Boolean(
        string='Delete Records',
        default=False,
        help='If enabled, matching records will be permanently deleted instead of being archived or cleared.',
    )
    config_active = fields.Boolean(
        string='Configuration Active',
        default=True,
        help='Disable this to skip this retention rule without deleting it.',
    )
    last_run = fields.Datetime(string='Last Run', readonly=True)
    last_processed_count = fields.Integer(string='Last Processed Count', readonly=True)

    @api.depends('model_id', 'age', 'age_months', 'age_days')
    def _compute_name(self):
        for record in self:
            if record.model_id:
                period = []
                years = int(record.age or 0)
                months = int(record.age_months or 0)
                days = int(record.age_days or 0)
                if years:
                    period.append('%s year(s)' % years)
                if months:
                    period.append('%s month(s)' % months)
                if days:
                    period.append('%s day(s)' % days)
                record.name = '%s - %s' % (
                    record.model_id.name,
                    ', '.join(period) or '0 day(s)',
                )
            else:
                record.name = 'Data Retention'

    @api.onchange('archive_record')
    def _onchange_archive_record(self):
        if self.archive_record:
            self.delete_record = False

    @api.onchange('delete_record')
    def _onchange_delete_record(self):
        if self.delete_record:
            self.archive_record = False

    @api.onchange('model_id')
    def _onchange_model_id(self):
        self.field_ids = [(5, 0, 0)]
        if self.model_id:
            return {
                'domain': {
                    'field_ids': self._get_allowed_field_domain(self.model_id.id)
                }
            }
        return {'domain': {'field_ids': [('id', '=', False)]}}

    @api.constrains('age', 'age_months', 'age_days')
    def _check_age(self):
        for record in self:
            if record.age < 0 or record.age != int(record.age):
                raise ValidationError(_('Years must be a whole number greater than or equal to zero.'))
            if not (record.age or int(record.age_months or 0) or int(record.age_days or 0)):
                raise ValidationError(_('Retention period must be greater than zero.'))

    @api.constrains('model_id', 'field_ids')
    def _check_field_ids(self):
        allowed_types = self._get_allowed_field_types()
        system_fields = self._get_system_field_names()
        for record in self:
            for field in record.field_ids:
                if field.model_id != record.model_id:
                    raise ValidationError(_('All selected fields must belong to the selected model.'))
                if field.name in system_fields:
                    raise ValidationError(_('System field "%s" cannot be cleared.') % field.name)
                if field.required:
                    raise ValidationError(_('Required field "%s" cannot be cleared.') % field.field_description)
                if field.readonly:
                    raise ValidationError(_('Readonly field "%s" cannot be cleared.') % field.field_description)
                if field.ttype not in allowed_types:
                    raise ValidationError(_('Field "%s" has unsupported type "%s".') % (
                        field.field_description,
                        field.ttype,
                    ))

    @api.model
    def _get_allowed_field_types(self):
        return [
            'char',
            'text',
            'html',
            'integer',
            'float',
            'monetary',
            'boolean',
            'date',
            'datetime',
            'selection',
            'many2one',
            'binary',
        ]

    @api.model
    def _get_system_field_names(self):
        return [
            'id',
            'display_name',
            'create_uid',
            'create_date',
            'write_uid',
            'write_date',
            'active',
        ]

    def _get_anonymized_values(self):
        self.ensure_one()
        values = {}
        for field in self.field_ids:
            if field.ttype in ('char', 'text', 'html'):
                values[field.name] = 'Anonymous'
            elif field.ttype == 'integer':
                values[field.name] = 0
            elif field.ttype in ('float', 'monetary'):
                values[field.name] = 0.0
            else:
                values[field.name] = False
        return values

    @api.model
    def _get_allowed_field_domain(self, model_id):
        return [
            ('model_id', '=', model_id),
            ('name', 'not in', self._get_system_field_names()),
            ('required', '=', False),
            ('readonly', '=', False),
            ('ttype', 'in', self._get_allowed_field_types()),
        ]

    def action_run_retention(self):
        total = 0
        for config in self:
            total += config._run_single_retention()
        return total

    def toggle_config_active(self):
        for config in self:
            config.config_active = not config.config_active
        return True

    @api.model
    def cron_run_data_retention(self):
        configs = self.search([('config_active', '=', True)])
        return configs.action_run_retention()

    def _run_single_retention(self):
        self.ensure_one()
        processed_count = 0

        if not self.model_name or (not self.field_ids and not self.delete_record):
            self.write({
                'last_run': fields.Datetime.now(),
                'last_processed_count': processed_count,
            })
            return processed_count

        model = self.env[self.model_name].sudo()
        current_datetime = fields.Datetime.now()
        cutoff_date = current_datetime - relativedelta(
            years=int(self.age),
            months=int(self.age_months),
            days=int(self.age_days),
        )
        records = model.search([('create_date', '<', cutoff_date)])

        if records:
            if self.delete_record:
                model_name = self.model_name
                config_id = self.id
                for record in records:
                    record_id = record.id
                    try:
                        with self.env.cr.savepoint():
                            record.unlink()
                    except Exception:
                        _logger.exception(
                            'Data retention could not delete record ID %s from model %s using config ID %s',
                            record_id,
                            model_name,
                            config_id,
                        )
                    else:
                        processed_count += 1
            else:
                values = self._get_anonymized_values()
                if self.archive_record and 'active' in model._fields:
                    values['active'] = False

                try:
                    records.write(values)
                    processed_count = len(records)
                except Exception:
                    _logger.exception(
                        'Data retention failed for model %s using config ID %s',
                        self.model_name,
                        self.id,
                    )
                    raise

        self.write({
            'last_run': fields.Datetime.now(),
            'last_processed_count': processed_count,
        })
        return processed_count
