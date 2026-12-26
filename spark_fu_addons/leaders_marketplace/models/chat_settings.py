from odoo import api, fields, models

from ..tools import chat as chat_tools


class ResConfigSettingsChat(models.TransientModel):
    _inherit = "res.config.settings"

    chat_auto_reply_en = fields.Char(
        "Automatic reply (English)", config_parameter="leaders_marketplace.chat_auto_reply_en",
        help="Sent once, after the first message of a management chat. Empty: the standard text.")
    chat_auto_reply_ar = fields.Char(
        "Automatic reply (Arabic)", config_parameter="leaders_marketplace.chat_auto_reply_ar")
    chat_admin_email = fields.Char(
        "Management email", config_parameter="leaders_marketplace.chat_admin_email",
        help="Where the email goes when a message to the management waits 24 hours without an answer. "
             "Empty: the company's email.")
    chat_working_hours_en = fields.Char("Working hours (English)", config_parameter="leaders_marketplace.chat_working_hours_en")
    chat_working_hours_ar = fields.Char("Working hours (Arabic)", config_parameter="leaders_marketplace.chat_working_hours_ar")
    chat_virus_scan_status = fields.Char("Virus scan", compute="_compute_chat_virus_scan_status")

    @api.depends()
    def _compute_chat_virus_scan_status(self):
        found = chat_tools.scanner()
        for rec in self:
            rec.chat_virus_scan_status = rec.env._("Every file is scanned by %s.", found[0]) if found else rec.env._(
                "No virus scanner (ClamAV) is installed on the server: only JPG, PNG, PDF, Word and Excel files are accepted, but they are not scanned.")
