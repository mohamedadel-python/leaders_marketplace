"""Subscription plans (project guide: the display subscription is priced by period and number of products). The admin
lists the plans; a vendor picks one on the welcome page or on the contract page; the platform confirms the payment
and the vendor's subscription is extended by the plan's period."""
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class LeadersSubscriptionPlan(models.Model):
    _name = "leaders.subscription.plan"
    _description = "Vendor Subscription Plan"
    _order = "sequence, months, id"

    sequence = fields.Integer(default=10)
    name = fields.Char(required=True, translate=True)
    months = fields.Integer("Period (months)", required=True, default=1)
    max_products = fields.Integer("Products", help="How many products the vendor may list. 0: no limit.")
    price = fields.Monetary(required=True, currency_field="currency_id")
    currency_id = fields.Many2one("res.currency", default=lambda self: self.env.company.currency_id, required=True)
    note = fields.Char("Short note", translate=True, help="One line under the plan on the vendor's page.")
    highlight = fields.Boolean("Best value", help="Shown with a ribbon on the vendor's page.")
    active = fields.Boolean(default=True)

    _sql_constraints = [("months_positive", "check(months > 0)", "The period is at least one month."),
                        ("price_positive", "check(price >= 0)", "The price cannot be negative.")]

    def _leaders_monthly(self):
        self.ensure_one()
        return self.price / self.months if self.months else self.price


class LeadersSubscriptionOrder(models.Model):
    """A vendor's subscription to a plan for one period: pending until the platform confirms the payment."""
    _name = "leaders.subscription.order"
    _description = "Vendor Subscription"
    _inherit = ["mail.thread", "leaders.backoffice.mixin"]
    _order = "id desc"

    name = fields.Char(readonly=True, copy=False, default=lambda self: _("New"))
    vendor_id = fields.Many2one("res.partner", required=True, index=True, readonly=True)
    plan_id = fields.Many2one("leaders.subscription.plan", required=True, readonly=True)
    months = fields.Integer(readonly=True)
    price = fields.Monetary(readonly=True, currency_field="currency_id")
    currency_id = fields.Many2one("res.currency", readonly=True)
    state = fields.Selection([("pending", "Waiting for payment"), ("paid", "Paid"), ("cancelled", "Cancelled")],
                             default="pending", required=True, tracking=True, index=True)
    date_start = fields.Date("From", readonly=True)
    date_end = fields.Date("Until", readonly=True)
    paid_on = fields.Datetime(readonly=True)
    invoice_id = fields.Many2one("account.move", "Invoice", readonly=True, copy=False, ondelete="set null",
                                 help="The platform's invoice to the vendor for this subscription.")
    payment_id = fields.Many2one("account.payment", "Payment", readonly=True, copy=False, ondelete="set null",
                                 help="The vendor's payment of the invoice, received by the platform.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            plan = self.env["leaders.subscription.plan"].browse(vals.get("plan_id"))
            vals.setdefault("months", plan.months)
            vals.setdefault("price", plan.price)
            # a plan made before the company changed its currency may still name an old, inactive one
            vals.setdefault("currency_id", (plan.currency_id if plan.currency_id.active
                                            else self.env.company.currency_id).id)
            if vals.get("name", _("New")) == _("New"):
                vals["name"] = "SUB-%05d" % (self.search_count([]) + 1)
        return super().create(vals_list)

    @api.constrains("vendor_id", "state", "plan_id", "date_start", "date_end")
    def _check_one_plan_at_a_time(self):
        """A vendor is on one plan at any time: the paid periods of two different plans never overlap, and only
        one subscription waits for payment."""
        for rec in self:
            if rec.state == "pending" and self.search_count(
                    [("vendor_id", "=", rec.vendor_id.id), ("state", "=", "pending"), ("id", "!=", rec.id)]):
                raise UserError(_("The vendor already has a subscription waiting for payment."))
            if rec.state != "paid" or not (rec.date_start and rec.date_end):
                continue
            clash = self.search([("vendor_id", "=", rec.vendor_id.id), ("state", "=", "paid"), ("id", "!=", rec.id),
                                 ("plan_id", "!=", rec.plan_id.id), ("date_start", "<", rec.date_end),
                                 ("date_end", ">", rec.date_start)], limit=1)
            if clash:
                raise UserError(_("A vendor is on one plan at a time: %(a)s overlaps %(b)s.",
                                  a=rec.plan_id.name, b=clash.plan_id.name))

    def action_mark_paid(self):
        """The platform received the money. The vendor is on this plan from now on, and only on this plan:

        * the same plan as today's: one more period after the current one ends (a renewal);
        * no paid plan running (first plan, or the last one ended): a new period starts where the paid time
          ends, and the free period counts as paid time;
        * a different plan while another is still running: the new plan replaces it today and the days left on the
          old one are added to the new period, so the vendor loses no paid time.
        """
        self._leaders_check_backoffice("finance")
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.state != "pending":
                raise UserError(_("%(name)s is not waiting for payment: only a subscription waiting for payment can be "
                                  "marked as paid.", name=rec.name))
        for rec in self:
            vendor = rec.vendor_id.commercial_partner_id.sudo()
            if vendor.leaders_contract_model == "commission":
                raise UserError(_("%(vendor)s sells on commission, not on a subscription. Cancel this subscription, "
                                  "or approve the vendor's switch to a subscription first.", vendor=vendor.display_name))
            running = self.sudo().search([("vendor_id", "=", vendor.id), ("state", "=", "paid"),
                                          ("date_end", ">", today), ("id", "!=", rec.id)])
            other = running.filtered(lambda o: o.plan_id != rec.plan_id)
            until = vendor.leaders_subscription_until
            if other:
                left = max((until - today).days, 0) if until else 0
                for old in other:  # the old plan stops today
                    old.write({"date_end": min(old.date_end, today), "date_start": min(old.date_start, today)})
                start, extra = today, timedelta(days=left)
            else:
                # a new period starts where the paid time ends (the free period counts as paid time)
                start, extra = max(d for d in (today, until, vendor.leaders_free_until) if d), timedelta()
            end = start + relativedelta(months=rec.months) + extra
            vendor.write({"leaders_contract_model": "subscription", "leaders_subscription_plan_id": rec.plan_id.id,
                          "leaders_subscription_until": end})
            rec.write({"state": "paid", "date_start": start, "date_end": end, "paid_on": fields.Datetime.now()})
            rec._leaders_post_invoice_and_payment()
            vendor.message_post(
                body=_("Subscription %(plan)s paid: your products stay on the website until %(date)s.",
                       plan=rec.plan_id.name, date=end),
                partner_ids=(vendor.child_ids.filtered("email") or vendor).ids,
                message_type="comment", subtype_xmlid="mail.mt_comment")

    def _leaders_payment_journal(self):
        """Where the vendor's payment is received: the marketplace setting, else the first bank, else the first cash
        journal of the company."""
        Journal = self.env["account.journal"].sudo()
        raw = self.env["ir.config_parameter"].sudo().get_param("leaders_marketplace.subscription_payment_journal_id")
        journal = Journal.browse(int(raw)).exists() if raw and str(raw).isdigit() else Journal
        for kind in ("bank", "cash"):
            journal = journal or Journal.search([("type", "=", kind), ("company_id", "=", self.env.company.id)], limit=1)
        return journal

    def _leaders_post_invoice_and_payment(self):
        """The platform's money: a posted customer invoice to the vendor for the plan, and the payment received
        against it (so the invoice shows as paid). Without a sales journal or a bank/cash journal the step is
        skipped with a note, so the subscription itself is never blocked by the books."""
        self.ensure_one()
        if self.invoice_id:
            return self.invoice_id
        Accounting = self.env["leaders.marketplace.accounting"].sudo()
        company = self.env.company
        sale_journal = self.env["account.journal"].sudo().search(
            [("type", "=", "sale"), ("company_id", "=", company.id)], limit=1)
        if not sale_journal:
            self.message_post(body=_("No sales journal found: no invoice was made for this subscription."))
            return False
        accounts = Accounting._get_accounts()
        line = {
            "product_id": self.env.ref("leaders_marketplace.product_subscription").id,
            "name": _("Subscription %(plan)s (%(start)s to %(end)s)", plan=self.plan_id.name,
                      start=self.date_start, end=self.date_end),
            "quantity": 1.0, "price_unit": self.price,
            "tax_ids": [(6, 0, Accounting._commission_tax_ids().ids)],
        }
        account = accounts.get("fee_income") or accounts.get("commission_income")
        if account:
            line["account_id"] = account
        invoice = self.env["account.move"].sudo().create({
            "move_type": "out_invoice", "partner_id": self.vendor_id.commercial_partner_id.id,
            "journal_id": sale_journal.id,
            "currency_id": (self.currency_id if self.currency_id.active else company.currency_id).id,
            "invoice_date": fields.Date.context_today(self), "invoice_origin": self.name,
            "ref": _("Subscription %s", self.name), "invoice_line_ids": [(0, 0, line)],
        })
        invoice.action_post()
        self.invoice_id = invoice
        journal = self._leaders_payment_journal()
        if not journal:
            self.message_post(body=_("Invoice %s posted. No bank or cash journal found: register its payment by hand.",
                                     invoice.name))
            return invoice
        payment = self.env["account.payment"].sudo().create({
            "payment_type": "inbound", "partner_type": "customer",
            "partner_id": invoice.partner_id.id, "amount": invoice.amount_total,
            "currency_id": invoice.currency_id.id, "journal_id": journal.id,
            "memo": _("Subscription %s", self.name),
        })
        payment.action_post()
        self.payment_id = payment
        receivable = invoice.line_ids.filtered(
            lambda l: l.account_id.account_type == "asset_receivable" and not l.reconciled)
        pay_lines = payment.move_id.line_ids.filtered(
            lambda l: l.account_id in receivable.account_id and not l.reconciled)
        if receivable and pay_lines:
            (receivable + pay_lines).reconcile()
        self.message_post(body=_("Invoice %(invoice)s posted and its payment %(payment)s registered.",
                                 invoice=invoice.name, payment=payment.name))
        return invoice

    def action_open_invoice(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": "account.move", "res_id": self.invoice_id.id,
                "view_mode": "form", "target": "current"}

    def action_cancel(self):
        self._leaders_check_backoffice("finance")
        self.filtered(lambda r: r.state == "pending").write({"state": "cancelled"})


class ResPartnerSubscriptionPlan(models.Model):
    _inherit = "res.partner"

    leaders_subscription_plan_id = fields.Many2one("leaders.subscription.plan", "Subscription plan", tracking=True)
    leaders_subscription_order_ids = fields.One2many("leaders.subscription.order", "vendor_id", "Subscriptions")

    def leaders_request_plan(self, plan):
        """The vendor picks a plan: one pending subscription to pay (a new pick replaces the unpaid one). The vendor
        is on the picked plan only once the platform confirms the payment; until then the plan they have stays."""
        vendor = self.commercial_partner_id.sudo()
        plan = plan.sudo().exists().filtered("active")
        if not plan:
            raise UserError(_("Choose one of the plans."))
        if vendor.leaders_contract_model == "commission":
            raise UserError(_("You sell on commission. Ask for a switch to a subscription first; then choose a plan."))
        Order = self.env["leaders.subscription.order"].sudo()
        Order.search([("vendor_id", "=", vendor.id), ("state", "=", "pending")]).write({"state": "cancelled"})
        order = Order.create({"vendor_id": vendor.id, "plan_id": plan.id})
        vals = {}
        if not vendor.leaders_contract_model:
            vals.update(leaders_contract_model="subscription",
                        leaders_contract_chosen_on=fields.Date.context_today(self))
        if not vendor.leaders_subscription_until:  # covered by the free period until the first payment
            vals["leaders_subscription_until"] = vendor.leaders_free_until or fields.Date.context_today(self)
        if vals:
            vendor.write(vals)
        return order
