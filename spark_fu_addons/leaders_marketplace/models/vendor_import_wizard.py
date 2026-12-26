"""Back office: the marketplace team uploads a vendor's product sheet on the vendor's behalf.

The vendor can already import his own sheet from his portal. When a vendor e-mails the sheet instead, the
team opens this wizard, picks the vendor and the kind of sheet, downloads the same template the vendor gets,
and uploads the filled file. It creates the same ``leaders.vendor.import`` job (validated first, confirmed
by a second click), so there is one import path and one set of rules.
"""
import base64

from odoo import _, api, fields, models
from odoo.exceptions import UserError

MAX_FILE_BYTES = 10 * 1024 * 1024


class VendorImportWizard(models.TransientModel):
    _name = "leaders.vendor.import.wizard"
    _description = "Upload a product sheet for a vendor"

    vendor_id = fields.Many2one("res.partner", string="Vendor", required=True,
                                domain=[("is_marketplace_vendor", "=", True), ("vendor_state", "=", "approved")])
    kind = fields.Selection(selection="_selection_kind", string="What the sheet contains", required=True,
                            default="eq_new_sale")
    template_format = fields.Selection([("xlsx", "Excel (.xlsx)"), ("csv", "CSV")], string="Template format",
                                       default="xlsx", required=True)
    file = fields.Binary(string="Filled sheet")
    filename = fields.Char()
    submit_after_import = fields.Boolean(
        string="Submit for review after import",
        help="New offers (and the products they create) are sent for review once created.")

    @api.model
    def _selection_kind(self):
        """The sheets the vendor's own page offers come first; the two old sheets (still accepted) come last."""
        Import = self.env["leaders.vendor.import"]
        kinds = Import._fields["kind"]._description_selection(self.env)
        current = Import._leaders_download_kinds(kinds)
        return current + [kind for kind in kinds if kind not in current]

    def action_download_template(self):
        """The template of the chosen kind, the one the vendor downloads in his own portal."""
        self.ensure_one()
        return {"type": "ir.actions.act_url", "target": "self",
                "url": "/leaders/admin/import/template/%s.%s" % (self.kind, self.template_format)}

    def action_upload(self):
        """Create the import job for the vendor and check the file; the team confirms it on the job."""
        self.ensure_one()
        if not self.file or not self.filename:
            raise UserError(_("Choose the filled sheet to upload."))
        if not self.filename.lower().endswith((".xlsx", ".csv")):
            raise UserError(_("Upload an .xlsx or .csv file."))
        data = base64.b64decode(self.file)
        if not data or len(data) > MAX_FILE_BYTES:
            raise UserError(_("The file is empty or larger than 10 MB."))
        Import = self.env["leaders.vendor.import"].sudo()  # as the vendor portal does; the job names who uploaded
        job = Import.create({
            "vendor_id": self.vendor_id.id, "user_id": self.env.user.id, "kind": self.kind,
            "file": self.file, "filename": self.filename,
            "submit_after_import": self.submit_after_import,
        })
        if job._leaders_count_rows() <= Import._LEADERS_SYNC_ROWS:
            job.action_validate()
        else:
            Import._leaders_trigger_cron()
        return {"type": "ir.actions.act_window", "res_model": "leaders.vendor.import", "res_id": job.id,
                "view_mode": "form", "target": "current"}
