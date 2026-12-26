"""Pre-listing inspection result: the vendor pays the inspection, whether the product matches its listing or not.

The admin picks the default way in the settings (deducted from the next settlement, or a separate invoice);
the reviewer can change the amount and the way for one mismatch case in the wizard.
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ProductTemplateInspection(models.Model):
    _inherit = "product.template"

    leaders_inspection_cost = fields.Monetary(
        "Inspection cost in the price", currency_field="currency_id", copy=False,
        groups="leaders_marketplace.group_marketplace_reviewer,leaders_marketplace.group_marketplace_manager",
        help="The pre-listing inspection the vendor pays. It is added to the price the buyer sees (never shown as an "
             "inspection fee), so the vendor gets it back when the machine sells. Only the platform sees it.")
    leaders_inspection_billed = fields.Boolean(
        "Inspection billed to the vendor", copy=False, readonly=True,
        help="The inspection cost was already billed to the vendor.")
    leaders_inspection_result = fields.Selection(
        [("passed", "Matches the listing"), ("mismatch", "Does not match the listing")],
        string="Inspection result", copy=False, readonly=True, tracking=True)

    @api.model
    def _leaders_inspection_separate(self):
        """Setting: the inspection cost is left out of the price the buyer sees (the vendor pays it either way)."""
        return self.env["ir.config_parameter"].sudo().get_param("leaders_marketplace.inspection_separate") in (
            "True", "true", "1")

    def _leaders_inspection_surcharge(self):
        """What the inspection adds to the price the buyer sees: its cost, or nothing when the setting leaves it out."""
        self.ensure_one()
        if self._leaders_inspection_separate():
            return 0.0
        return self.sudo().leaders_inspection_cost or 0.0

    def action_leaders_inspection_passed(self):
        self._leaders_check_backoffice("reviewer")
        self.sudo().write({"leaders_inspected": True, "leaders_inspection_result": "passed"})
        self._leaders_log_inspection(_("Inspection: matches the listing"))
        self._leaders_bill_inspection()

    def action_leaders_inspection_charge(self):
        """For a cost typed after the inspection passed (the pass button is gone by then)."""
        self._leaders_check_backoffice("reviewer")
        self.filtered(lambda t: t.leaders_inspection_result == "passed")._leaders_bill_inspection()

    def _leaders_bill_inspection(self):
        """Bill the inspection cost to the vendor, once per product, the way the settings say."""
        Wizard = self.env["leaders.inspection.mismatch.wizard"].sudo()
        for tmpl in self.sudo().filtered(lambda t: t.leaders_inspection_cost > 0 and not t.leaders_inspection_billed):
            vendor = tmpl.marketplace_vendor_id.commercial_partner_id
            if not vendor:
                continue
            wizard = Wizard.create({
                "product_tmpl_id": tmpl.id, "amount": tmpl.leaders_inspection_cost,
                "reason": _("Inspection of the listing")})
            charge = wizard._charge_invoice(vendor, matches=True) if wizard.mode == "invoice" \
                else wizard._charge_wallet(vendor, matches=True)
            tmpl.write({"leaders_inspection_billed": True})
            tmpl.message_post(body=_("Inspection cost %(amount)s billed to %(vendor)s (%(ref)s).",
                                     amount=tmpl.leaders_inspection_cost, vendor=vendor.display_name,
                                     ref=wizard._charge_ref(charge)))

    def _leaders_log_inspection(self, note):
        """The asset log of a rental machine keeps the result of its last inspection."""
        for tmpl in self.filtered(lambda t: t.leaders_rentable):
            self.env["leaders.asset.move"].sudo().create({
                "product_tmpl_id": tmpl.id, "state": tmpl.leaders_asset_state or "available", "note": note})

    def action_leaders_inspection_mismatch(self):
        self.ensure_one()
        self._leaders_check_backoffice("reviewer")
        return {
            "type": "ir.actions.act_window", "res_model": "leaders.inspection.mismatch.wizard", "view_mode": "form",
            "target": "new", "name": _("Inspection does not match"),
            "context": {"default_product_tmpl_id": self.id},
        }


class InspectionMismatchWizard(models.TransientModel):
    _name = "leaders.inspection.mismatch.wizard"
    _description = "Inspection Does Not Match"

    def _default_mode(self):
        return self.env["ir.config_parameter"].sudo().get_param("leaders_marketplace.inspection_fee_mode") or "deduct"

    def _default_amount(self):
        try:
            return float(self.env["ir.config_parameter"].sudo().get_param("leaders_marketplace.inspection_fee_amount") or 0)
        except ValueError:
            return 0.0

    product_tmpl_id = fields.Many2one("product.template", string="Product", required=True, readonly=True)
    vendor_id = fields.Many2one("res.partner", compute="_compute_vendor_id", string="Vendor")
    amount = fields.Monetary("Inspection fee", currency_field="currency_id", default=_default_amount)
    currency_id = fields.Many2one("res.currency", default=lambda self: self.env.company.currency_id)
    mode = fields.Selection(
        [("deduct", "Deduct from the vendor's next settlement"), ("invoice", "Separate invoice to the vendor")],
        string="Charged by", required=True, default=_default_mode)
    reason = fields.Text("What does not match", required=True, help="Shown to the vendor as the rejection reason.")

    @api.depends("product_tmpl_id")
    def _compute_vendor_id(self):
        for wizard in self:
            wizard.vendor_id = wizard.product_tmpl_id.marketplace_vendor_id.commercial_partner_id

    def action_confirm(self):
        self.ensure_one()
        tmpl = self.product_tmpl_id
        tmpl._leaders_check_backoffice("reviewer")
        if self.amount < 0:
            raise UserError(_("The inspection fee cannot be negative."))
        vendor = self.vendor_id
        if self.amount and not vendor:
            raise UserError(_("This product has no vendor to charge the inspection to."))
        charge = False
        if self.amount:
            charge = self._charge_invoice(vendor) if self.mode == "invoice" else self._charge_wallet(vendor)
        tmpl.sudo().write({
            "leaders_inspected": False, "leaders_inspection_result": "mismatch",
            "marketplace_reject_reason": self.reason,
        })
        if tmpl.marketplace_state != "rejected":
            tmpl.action_marketplace_reject()
        how = dict(self._fields["mode"].selection)[self.mode]
        body = _("Inspection does not match the listing: %(reason)s", reason=self.reason)
        if charge:
            body += "\n" + _("Inspection fee %(amount)s charged to %(vendor)s (%(how)s, %(ref)s).",
                             amount=self.amount, vendor=vendor.display_name, how=how,
                             ref=self._charge_ref(charge))
        tmpl.sudo().message_post(body=body)
        tmpl._leaders_log_inspection(_("Inspection: does not match (%s)", self.reason))
        return {"type": "ir.actions.act_window_close"}

    def _charge_ref(self, charge):
        """The invoice number, or the wallet reference (a wallet line has no name of its own)."""
        return charge.display_name if charge._name == "account.move" else charge.reference

    def _charge_wallet(self, vendor, matches=False):
        return self.env["leaders.wallet.transaction"].sudo().create({
            "vendor_id": vendor.id, "type": "inspection_fee", "amount": -self.amount,
            "currency_id": self.currency_id.id, "state": "available", "available_date": fields.Date.today(),
            "reference": "INSP/%s" % self.product_tmpl_id.id,
            "note": _("Inspection of %(product)s: %(reason)s", product=self.product_tmpl_id.display_name, reason=self.reason),
        })

    def _charge_invoice(self, vendor, matches=False):
        accounts = self.env["leaders.marketplace.accounting"]._get_accounts()
        line = {
            "product_id": self.env.ref("leaders_marketplace.product_inspection_fee").id,
            "name": (_("Inspection of %s", self.product_tmpl_id.display_name) if matches
                     else _("Inspection of %s (does not match the listing)", self.product_tmpl_id.display_name)),
            "quantity": 1, "price_unit": self.amount,
            "tax_ids": [(6, 0, self.env["leaders.marketplace.accounting"]._commission_tax_ids().ids)],
        }
        if accounts.get("fee_income"):
            line["account_id"] = accounts["fee_income"]
        move = self.env["account.move"].sudo().create({
            "move_type": "out_invoice", "partner_id": vendor.id, "invoice_line_ids": [(0, 0, line)],
            "invoice_origin": self.product_tmpl_id.display_name,
        })
        move.action_post()
        return move
