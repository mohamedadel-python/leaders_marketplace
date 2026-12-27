"""Chat (SPK-FEAT-16): two kinds of conversation.

* ``admin``: a buyer or a vendor writes to the platform's management. It has a status like a ticket (new, in
  progress, resolved, closed) and gets one automatic reply. The vendor's chats belong to the vendor company: its
  owner and staff share them, on the website and in the vendor portal.
* ``product``: a buyer asks about one product. Who answers is fixed by the product: the vendor (subscription or
  free period) from the vendor portal, or the platform on behalf of the vendor (commission, rental). No status.

Nobody reaches a chat through the ORM's access rights: the controllers and the back office go through
``_leaders_party_of``, which says who the person is in this chat (``owner``, ``vendor`` or ``admin``) and whether
they may write.
"""
import base64
import logging
from datetime import timedelta

from psycopg2 import IntegrityError

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.osv import expression
from odoo.tools import html_escape

from ..tools import chat as chat_tools
from ..tools.chat import ChatError

_logger = logging.getLogger(__name__)

STATES = [("new", "New"), ("in_progress", "In progress"), ("resolved", "Resolved"), ("closed", "Closed")]
SELLER_TYPES = [("commission", "Commission"), ("rental", "Rental"), ("subscription", "Subscription"),
                ("free", "Free period"), ("platform", "Platform")]
# the kinds of chat of the back office; each has its own menu, screen and group
CHAT_TYPES = [("customers", "Customer chat"), ("vendors", "Vendor chat"),
              ("product_admin", "Product question (management)"), ("product_vendor", "Product question (vendor)")]
TYPE_GROUPS = {"customers": "leaders_marketplace.group_chat_customers", "vendors": "leaders_marketplace.group_chat_vendors",
               "product_admin": "leaders_marketplace.group_chat_product_admin",
               "product_vendor": "leaders_marketplace.group_chat_product_vendor"}
NO_REPLY_HOURS = 24
AUTO_REPLY_EN = "We received your message. A member of Sparkfu management will contact you"
AUTO_REPLY_AR = "تم استلام رسالتك، وسيتواصل معك أحد أفراد إدارة سباركفو"
PARAM_AUTO_EN = "leaders_marketplace.chat_auto_reply_en"
PARAM_AUTO_AR = "leaders_marketplace.chat_auto_reply_ar"
PARAM_ADMIN_EMAIL = "leaders_marketplace.chat_admin_email"
PARAM_HOURS_EN = "leaders_marketplace.chat_working_hours_en"
PARAM_HOURS_AR = "leaders_marketplace.chat_working_hours_ar"


class LeadersChatThread(models.Model):
    _name = "leaders.chat.thread"
    _description = "Chat"
    _inherit = ["mail.thread"]
    _order = "last_message_date desc, id desc"

    kind = fields.Selection([("admin", "Management chat"), ("product", "Product chat")], required=True, index=True,
                            readonly=True)
    user_id = fields.Many2one("res.users", string="Buyer / sender", index=True, ondelete="set null", readonly=True,
                              help="Who started the chat. Empty when the management started it with a vendor.")
    vendor_id = fields.Many2one(
        "res.partner", string="Vendor", index=True, ondelete="set null", readonly=True,
        help="Management chat: the vendor company the chat belongs to. Product chat: the vendor who sells the product.")
    product_tmpl_id = fields.Many2one("product.template", string="Product", index=True, ondelete="set null",
                                      readonly=True)
    source_thread_id = fields.Many2one("leaders.chat.thread", string="Asked from", readonly=True, ondelete="set null",
                                       help="The product chat the management asked the vendor about. Never shown to the vendor.")
    answered_by = fields.Selection([("vendor", "Vendor"), ("admin", "Management")], string="Answered by", index=True,
                                   readonly=True, help="Product chat: who has to answer.")
    seller_type = fields.Selection(SELLER_TYPES, readonly=True, index=True)
    state = fields.Selection(STATES, tracking=True, copy=False, index=True,
                             help="Management chats only; a product chat has no status.")
    state_changed_by = fields.Many2one("res.users", readonly=True, copy=False)
    state_changed_on = fields.Datetime(readonly=True, copy=False)
    superseded = fields.Boolean(readonly=True, copy=False, index=True,
                                help="The seller changed after this chat started: it is kept for reading only.")
    auto_replied = fields.Boolean(readonly=True, copy=False)
    chat_message_ids = fields.One2many("leaders.chat.message", "thread_id", string="Chat messages")
    last_message_id = fields.Many2one("leaders.chat.message", readonly=True, copy=False, ondelete="set null")
    last_message_date = fields.Datetime(readonly=True, copy=False, index=True)
    owner_read_id = fields.Integer(readonly=True, copy=False)
    vendor_read_id = fields.Integer(readonly=True, copy=False)
    admin_read_id = fields.Integer(readonly=True, copy=False)
    owner_seen = fields.Datetime(readonly=True, copy=False)
    vendor_seen = fields.Datetime(readonly=True, copy=False)
    admin_seen = fields.Datetime(readonly=True, copy=False)
    awaiting_since = fields.Datetime(readonly=True, copy=False, index=True,
                                     help="When the oldest message without an answer was sent.")
    reminder_sent = fields.Boolean(readonly=True, copy=False)
    no_reply = fields.Boolean(compute="_compute_no_reply", search="_search_no_reply", string="No reply")
    owner_name = fields.Char(compute="_compute_names")
    owner_type = fields.Selection([("user", "User"), ("vendor", "Vendor")], compute="_compute_names", string="Type")
    seller_name = fields.Char(compute="_compute_names", string="Vendor name")
    answered_label = fields.Char(compute="_compute_names", string="Answers")
    unread_admin = fields.Integer(compute="_compute_unread_admin", search="_search_unread_admin", string="Unread")
    last_text = fields.Char(compute="_compute_last_text", string="Last message")
    can_reply = fields.Boolean(compute="_compute_can_reply")
    conversation = fields.Html(compute="_compute_conversation", sanitize=False)
    closed_reason = fields.Char(compute="_compute_closed_reason", string="Read only because")
    message_count = fields.Integer(compute="_compute_message_count")
    chat_type = fields.Selection(CHAT_TYPES, compute="_compute_chat_type", string="Kind of chat")

    def init(self):
        # one chat per buyer, product and seller; a superseded one is kept apart (a new one starts after it)
        self.env.cr.execute("""CREATE UNIQUE INDEX IF NOT EXISTS leaders_chat_thread_product_uniq
                               ON leaders_chat_thread (user_id, product_tmpl_id, COALESCE(vendor_id, 0))
                               WHERE kind = 'product' AND NOT COALESCE(superseded, false)""")

    # ------------------------------------------------------------------ computed
    @api.depends("kind", "user_id", "vendor_id", "answered_by", "seller_type")
    def _compute_names(self):
        company = self.env.company.name or ""
        for thread in self:
            vendor = thread.vendor_id.sudo()
            vendor_name = (vendor.vendor_store_name or vendor.name or "") if vendor else ""
            if thread.kind == "admin" and vendor:
                owner = vendor_name
            else:
                owner = thread.user_id.sudo().partner_id.name or thread.user_id.name or ""
            thread.owner_name = owner
            thread.owner_type = "vendor" if thread.kind == "admin" and thread.vendor_id else "user"
            thread.seller_name = vendor_name
            thread.answered_label = (vendor_name if thread.answered_by == "vendor" else company) if thread.kind == "product" else ""

    @api.depends("awaiting_since", "state", "superseded", "answered_by")
    def _compute_no_reply(self):
        limit = fields.Datetime.now() - timedelta(hours=NO_REPLY_HOURS)
        for thread in self:
            thread.no_reply = bool(thread.awaiting_since and thread.awaiting_since <= limit
                                   and not thread._leaders_closed_reason(for_mail=True))

    def _search_no_reply(self, operator, value):
        limit = fields.Datetime.now() - timedelta(hours=NO_REPLY_HOURS)
        positive = (operator == "=" and value) or (operator == "!=" and not value)
        domain = [("awaiting_since", "!=", False), ("awaiting_since", "<=", limit),
                  "|", ("kind", "=", "product"), ("state", "in", ("new", "in_progress"))]
        return domain if positive else ["!"] + expression.normalize_domain(domain)

    @api.depends("owner_read_id", "admin_read_id", "last_message_id")
    def _compute_unread_admin(self):
        unread = self._leaders_unread("admin")
        for thread in self:
            thread.unread_admin = unread.get(thread.id, 0) if thread._leaders_admin_can_write() else 0

    def _search_unread_admin(self, operator, value):
        self.env["leaders.chat.message"].flush_model()
        self.flush_model(["admin_read_id", "kind", "answered_by"])
        self.env.cr.execute("""SELECT t.id FROM leaders_chat_thread t WHERE (t.kind = 'admin' OR t.answered_by = 'admin')
                               AND EXISTS (SELECT 1 FROM leaders_chat_message m WHERE m.thread_id = t.id
                                           AND m.side NOT IN ('admin', 'system') AND m.id > COALESCE(t.admin_read_id, 0))""")
        ids = [row[0] for row in self.env.cr.fetchall()]
        # "some unread" is any count above zero; the filters ask > 0, != 0, >= 1 or = 0
        value = value or 0
        some = {">": value < 1, ">=": value <= 1, "!=": value == 0, "=": value > 0, "<": value > 1, "<=": value >= 1}.get(operator, True)
        return [("id", "in" if some else "not in", ids)]

    @api.depends("last_message_id")
    def _compute_last_text(self):
        for thread in self:
            message = thread.last_message_id.sudo()
            text = message.body or ""
            if message.auto:
                text = message._leaders_auto_text(False)
            if not text and message.attachment_ids:
                text = _("Attachment")
            thread.last_text = " ".join(text.split())[:80]

    @api.depends("state", "kind", "answered_by", "superseded", "product_tmpl_id", "vendor_id")
    def _compute_can_reply(self):
        for thread in self:
            thread.can_reply = bool(self._leaders_is_agent(self.env.user) and thread._leaders_admin_can_write()
                                    and not thread._leaders_closed_reason())

    @api.depends("kind", "vendor_id", "answered_by")
    def _compute_chat_type(self):
        for thread in self:
            thread.chat_type = thread._leaders_type()

    def _leaders_type(self):
        self.ensure_one()
        if self.kind == "admin":
            return "vendors" if self.vendor_id else "customers"
        return "product_admin" if self.answered_by == "admin" else "product_vendor"

    def _compute_message_count(self):
        for thread in self:
            thread.message_count = len(thread.chat_message_ids)

    def _compute_closed_reason(self):
        for thread in self:
            thread.closed_reason = thread._leaders_closed_reason() or ""

    def _compute_display_name(self):
        for thread in self:
            if thread.kind == "product":
                thread.display_name = "%s - %s" % (thread.product_tmpl_id.display_name or "", thread.owner_name or "")
            else:
                thread.display_name = thread.owner_name or _("Management chat")

    @api.depends("chat_message_ids", "chat_message_ids.body")
    def _compute_conversation(self):
        for thread in self:
            rows = []
            for message in thread.chat_message_ids.sorted("id"):
                view = message._leaders_view("admin", self.env.user, False)
                files = "".join('<div><a href="/leaders/chat/file/%s" target="_blank">%s</a></div>' % (
                    f["id"], html_escape(f["name"])) for f in view["files"])
                side = {"owner": "start", "vendor": "end", "admin": "end", "system": "center"}[message.side]
                rows.append(
                    '<div style="text-align:%s;margin:6px 0"><div style="display:inline-block;max-width:75%%;padding:6px 10px;'
                    'border-radius:10px;background:%s;text-align:start"><div style="font-size:11px;color:#6c757d">%s · %s</div>'
                    '<div style="white-space:pre-wrap">%s</div>%s</div></div>' % (
                        "left" if side == "start" else ("center" if side == "center" else "right"),
                        {"owner": "#eef1f4", "vendor": "#e7f1ff", "admin": "#e6f4ea", "system": "#fff3cd"}[message.side],
                        html_escape(view["senderName"]),
                        fields.Datetime.context_timestamp(thread, message.create_date).strftime("%Y-%m-%d %H:%M"),
                        html_escape(view["text"]), files))
            thread.conversation = "".join(rows) or "<div class='text-muted'>%s</div>" % html_escape(_("No messages yet."))

    # ------------------------------------------------------------------ who is who
    @api.model
    def _leaders_vendor_of(self, user):
        """The vendor company ``user`` works for (owner or staff), or an empty recordset."""
        user = user.sudo()
        company = user.partner_id.commercial_partner_id
        if company.is_marketplace_vendor and company.vendor_state in ("approved", "frozen") \
                and user.has_group("leaders_marketplace.group_vendor_staff"):
            return company
        return self.env["res.partner"]

    @api.model
    def _leaders_vendor_users(self, vendor):
        staff = self.env.ref("leaders_marketplace.group_vendor_staff")
        return self.env["res.users"].sudo().search([
            ("partner_id.commercial_partner_id", "=", vendor.commercial_partner_id.id),
            ("groups_id", "in", staff.ids), ("active", "=", True)])

    def _leaders_staff_sees(self, user):
        """``user`` is of the back office and reads this kind of chat."""
        self.ensure_one()
        user = user.sudo()
        return not user.share and user.has_group(TYPE_GROUPS[self._leaders_type()])

    @api.model
    def _leaders_staff_for(self, thread):
        """The people of the back office who read the kind of chat of ``thread``."""
        group = self.env.ref(TYPE_GROUPS[thread._leaders_type()])
        viewer = self.env.ref("leaders_marketplace.group_chat_viewer")
        users = self.env["res.users"].sudo().search([("groups_id", "in", (group | viewer).ids), ("share", "=", False),
                                                     ("active", "=", True)])
        return users.filtered(lambda u: u.has_group(TYPE_GROUPS[thread._leaders_type()]))

    @api.model
    def _leaders_is_agent(self, user):
        return not user.share and user.has_group("leaders_marketplace.group_chat_agent")

    def _leaders_party_of(self, user):
        """``owner``, ``vendor`` or ``admin`` when ``user`` takes part in the chat, else None."""
        self.ensure_one()
        user = user.sudo()
        if self._leaders_staff_sees(user):
            return "admin"
        if not user.share:  # staff without the group of this kind of chat
            return None
        if self.kind == "admin":
            if self.user_id and self.user_id == user and not self.vendor_id:
                return "owner"
            vendor = self._leaders_vendor_of(user)
            if self.vendor_id and vendor and vendor == self.vendor_id.commercial_partner_id:
                return "owner"
            return None
        if self.user_id == user:
            return "owner"
        if self.answered_by == "vendor":
            vendor = self._leaders_vendor_of(user)
            if vendor and vendor == self.vendor_id.commercial_partner_id:
                return "vendor"
        return None

    def _leaders_admin_can_write(self):
        self.ensure_one()
        return self.kind == "admin" or self.answered_by == "admin"

    def _leaders_newest_first(self):
        """The chats by their last message (the newest first); the id of the message is exact where dates tie."""
        return self.sorted(lambda t: t.last_message_id.id or 0, reverse=True)

    @api.model
    def _leaders_visible_domain(self, user, party):
        """The chats ``user`` sees in the list of their ``party`` (``owner``: website and app; ``vendor``: the
        vendor portal's questions of buyers)."""
        vendor = self._leaders_vendor_of(user)
        if party == "vendor":
            if not vendor:
                return [("id", "=", 0)]
            return [("kind", "=", "product"), ("answered_by", "=", "vendor"), ("vendor_id", "=", vendor.id)]
        mine = [("kind", "=", "product"), ("user_id", "=", user.id)]
        own = [("user_id", "=", user.id), ("vendor_id", "=", False)]
        if vendor:  # the vendor company's chats are shared by its owner and staff
            own = expression.OR([own, [("vendor_id", "=", vendor.id)]])
        return expression.OR([mine, expression.AND([[("kind", "=", "admin")], own])])

    # ------------------------------------------------------------------ state of the chat
    def _leaders_closed_reason(self, for_mail=False):
        """Why nobody can write in this chat now: ``closed``, ``superseded``, ``product_unavailable``; or ''."""
        self.ensure_one()
        if self.kind == "admin":
            if self.state == "closed":
                return "closed"
            if for_mail and self.state == "resolved":
                return "resolved"
            return ""
        if self.superseded or self.answered_by != self._leaders_current_responder():
            return "superseded"
        return "product_unavailable" if self._leaders_unavailable(self.product_tmpl_id, self.vendor_id) else ""

    @api.model
    def _leaders_unavailable(self, tmpl, vendor):
        """The product is archived, sold out, not shown any more, or its vendor is not active: a chat about it
        is only for reading."""
        tmpl, vendor = tmpl.sudo(), vendor.sudo()
        if not tmpl or not tmpl.active or not tmpl.is_published or tmpl.marketplace_state != "published":
            return True
        if vendor and (not vendor.is_marketplace_vendor or vendor.vendor_state != "approved"):
            return True
        from ..services.storefront import Storefront
        return bool(tmpl.leaders_kind and Storefront(self.env).no_seller(tmpl))

    def _leaders_current_responder(self):
        self.ensure_one()
        return self._leaders_resolve(self.product_tmpl_id, self.vendor_id)["answered_by"]

    @api.model
    def _leaders_resolve(self, tmpl, vendor):
        """Who answers a question about ``tmpl`` sold by ``vendor`` (empty: the platform itself).

        ``{answered_by, seller_type}``. A rental machine and a commission vendor's product are answered by the
        management. A subscription vendor (a vendor in the free period counts as one) answers by themself, unless
        the product is shown under the platform's name, which would give their name away.
        """
        tmpl, vendor = tmpl.sudo(), vendor.sudo().commercial_partner_id if vendor else self.env["res.partner"]
        if tmpl.leaders_rentable:
            return {"answered_by": "admin", "seller_type": "rental"}
        if not vendor or not vendor.is_marketplace_vendor:
            return {"answered_by": "admin", "seller_type": "platform"}
        model = vendor.leaders_contract_model
        if model == "commission":
            return {"answered_by": "admin", "seller_type": "commission"}
        hidden = vendor._leaders_publisher_is_platform(tmpl)
        return {"answered_by": "admin" if hidden else "vendor", "seller_type": "subscription" if model else "free"}

    # ------------------------------------------------------------------ messages
    @api.model
    def _leaders_prepare(self, text, files):
        """Check what a person wants to send. ``files`` is ``[(filename, bytes)]``. Raises ``ChatError`` (422)."""
        text = (text or "").replace("\r\n", "\n").strip()
        files = list(files or [])
        if len(text) > chat_tools.MAX_TEXT:
            raise ChatError(422, "validation_error", "Maximum 1000 characters", {"text": "Maximum 1000 characters"})
        if len(files) > chat_tools.MAX_FILES:
            raise ChatError(422, "validation_error", "Up to 5 files in a message",
                            {"files": "Up to 5 files in a message"})
        if not text and not files:
            raise ChatError(422, "validation_error", "Write a message or attach a file.",
                            {"text": "Write a message or attach a file."})
        checked = []
        for filename, data in files:
            name, mimetype = chat_tools.inspect(filename, data)
            checked.append((name, mimetype, data))
        return {"text": text, "files": checked}

    def _leaders_post(self, party, user, text, files=None, client_uid=None):
        """Send a message into this chat as ``party``; returns the message. Raises ``ChatError``."""
        prepared = self._leaders_prepare(text, files)
        return self._leaders_post_prepared(party, user, prepared, client_uid)

    def _leaders_post_prepared(self, party, user, prepared, client_uid=None):
        self.ensure_one()
        Message = self.env["leaders.chat.message"].sudo()
        if client_uid:
            same = Message.search([("thread_id", "=", self.id), ("client_uid", "=", client_uid[:64])], limit=1)
            if same and same.side == party:  # the same message sent again after a bad connection: it is there once
                return same
            if same:  # the id belongs to the other side of the chat: this message just has no id
                client_uid = None
        reason = self._leaders_closed_reason()
        if reason:
            raise ChatError(409, "chat_closed" if reason == "closed" else "chat_read_only",
                            _chat_reason_text(reason), extra={"reason": reason})
        if party == "admin" and not (self._leaders_is_agent(user) and self._leaders_staff_sees(user)
                                    and self._leaders_admin_can_write()):
            raise ChatError(403, "forbidden", "You cannot write in this chat.")
        if party == "vendor" and self.answered_by != "vendor":
            raise ChatError(403, "forbidden", "You cannot write in this chat.")
        if party != "admin" and not self.env["leaders.auth.rate"].sudo().hit(
                "chat_msg:%s" % user.id, chat_tools.MAX_PER_MINUTE, 60):
            raise ChatError(429, "rate_limited", "Too many messages. Wait a minute and try again")
        message = Message.create({
            "thread_id": self.id, "side": party, "author_id": user.id, "body": prepared["text"],
            "client_uid": (client_uid or "")[:64] or False})
        for name, mimetype, data in prepared["files"]:
            attachment = self.env["ir.attachment"].sudo().create({
                "name": name, "datas": base64.b64encode(data), "mimetype": mimetype, "public": False,
                "res_model": "leaders.chat.message", "res_id": message.id})
            message.attachment_ids = [(4, attachment.id)]
        self._leaders_after_message(message, party)
        return message

    def _leaders_after_message(self, message, party):
        """What a new message changes in the chat: markers, the wait for an answer, the status, the auto reply."""
        self.ensure_one()
        responder = "admin" if self.kind == "admin" else self.answered_by
        vals = {"last_message_id": message.id, "last_message_date": fields.Datetime.now(), "%s_read_id" % party: message.id}
        if party == "owner":
            if not self.awaiting_since:
                vals.update(awaiting_since=message.create_date, reminder_sent=False)
        elif party == responder:
            vals.update(awaiting_since=False, reminder_sent=False)
        self.sudo().write(vals)
        if self.kind == "admin":
            if party == "owner" and self.state == "resolved":
                self._leaders_set_state("in_progress", message.author_id, silent=True)
            elif party == "admin" and self.state == "new":
                self._leaders_set_state("in_progress", message.author_id, silent=True)
            if party == "owner" and not self.auto_replied and self.state != "closed" and not self._leaders_admin_started():
                self.sudo().auto_replied = True
                auto = self.env["leaders.chat.message"].sudo().create({"thread_id": self.id, "side": "system", "auto": True})
                self.sudo().write({"last_message_id": auto.id, "last_message_date": fields.Datetime.now(),
                                   "owner_read_id": auto.id})
        self.env["leaders.chat.notify"]._leaders_new_message(self, message, party)

    def _leaders_admin_started(self):
        self.ensure_one()
        first = self.env["leaders.chat.message"].sudo().search([("thread_id", "=", self.id)], order="id", limit=1)
        return bool(first and first.side == "admin")

    def _leaders_set_state(self, state, user, silent=False):
        self.ensure_one()
        if self.kind != "admin" or state not in dict(STATES):
            raise UserError(_("Only a management chat has a status."))
        if state == self.state:
            return
        self.sudo().write({"state": state, "state_changed_by": user.id, "state_changed_on": fields.Datetime.now()})
        if state in ("resolved", "closed") and not silent:
            self.env["leaders.chat.notify"]._leaders_status_changed(self)

    # ------------------------------------------------------------------ the back office
    def web_read(self, specification):
        result = super().web_read(specification)
        if len(self) == 1 and self._leaders_is_agent(self.env.user) and self._leaders_admin_can_write():
            self._leaders_mark_read("admin")  # opening the chat is reading it
        return result

    def _leaders_require_agent(self):
        if not self._leaders_is_agent(self.env.user):
            raise UserError(_("You cannot write in this chat."))

    def action_set_state(self):
        self._leaders_require_agent()
        state = self.env.context.get("chat_state")
        for thread in self:
            thread._leaders_set_state(state, self.env.user)
        return True

    def action_refresh(self):
        return {"type": "ir.actions.client", "tag": "soft_reload"}

    def action_ask_vendor(self):
        self.ensure_one()
        self._leaders_require_agent()
        return {"type": "ir.actions.act_window", "name": _("Ask the vendor"), "res_model": "leaders.chat.ask.vendor",
                "view_mode": "form", "target": "new", "context": {"default_thread_id": self.id}}

    def action_open_source(self):
        self.ensure_one()
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": self.source_thread_id.id,
                "view_mode": "form", "target": "current"}

    # ------------------------------------------------------------------ reading
    def _leaders_unread(self, party):
        """``{thread id: number of messages ``party`` has not opened}``."""
        if not self.ids:
            return {}
        self.env["leaders.chat.message"].flush_model()
        self.flush_model(["owner_read_id", "vendor_read_id", "admin_read_id"])
        column = {"owner": "owner_read_id", "vendor": "vendor_read_id", "admin": "admin_read_id"}[party]
        self.env.cr.execute(
            """SELECT m.thread_id, COUNT(*) FROM leaders_chat_message m JOIN leaders_chat_thread t ON t.id = m.thread_id
               WHERE t.id IN %%s AND m.side NOT IN (%%s, 'system') AND m.id > COALESCE(t.%s, 0) GROUP BY m.thread_id""" % column,
            (tuple(self.ids), party))
        return dict(self.env.cr.fetchall())

    def _leaders_mark_read(self, party):
        """The person opened the chat: what is there is read, and they are looking at it now."""
        self.ensure_one()
        last = self.env["leaders.chat.message"].sudo().search([("thread_id", "=", self.id)], order="id desc", limit=1)
        vals = {"%s_seen" % party: fields.Datetime.now()}
        if last and (party != "admin" or self._leaders_admin_can_write()):  # the management only looking in leaves it unread
            vals["%s_read_id" % party] = last.id
        self.sudo().write(vals)
        self._leaders_read_bell(party)

    def _leaders_read_bell(self, party):
        """The bell keeps one entry for the chat while it is unread, and a new message sends no push until it is read:
        opening the chat reads it, for everybody who shares the chat."""
        self.ensure_one()
        if party == "admin":
            return
        if party == "vendor" or (self.kind == "admin" and self.vendor_id):
            users = self._leaders_vendor_users(self.vendor_id)
        else:
            users = self.user_id.sudo()
        if users:
            self.env["leaders.inbox.entry"].sudo().search([
                ("user_id", "in", users.ids), ("event", "in", ("chat_message", "chat_status")), ("res_model", "=", self._name),
                ("res_id", "=", self.id), ("read", "=", False)]).write({"read": True})

    def _leaders_is_watching(self, party):
        self.ensure_one()
        seen = self["%s_seen" % party]
        return bool(seen and seen >= fields.Datetime.now() - timedelta(seconds=chat_tools.POLL_SECONDS))

    # ------------------------------------------------------------------ starting a chat
    @api.model
    def _leaders_started_with(self, user, client_uid):
        """``(chat, message)`` when this first message was already sent (the app tries again after a bad connection),
        else None. Two tries at the same moment wait for each other."""
        if not client_uid:
            return None
        client_uid = client_uid[:64]
        self.env.cr.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ["chat_start:%s:%s" % (user.id, client_uid)])
        message = self.env["leaders.chat.message"].sudo().search([
            ("client_uid", "=", client_uid), ("author_id", "=", user.id), ("side", "=", "owner"),
            ("thread_id.kind", "=", "admin")], limit=1)
        return (message.thread_id, message) if message else None

    @api.model
    def _leaders_start_admin(self, user, prepared, client_uid=None):
        """A buyer or a vendor starts a chat with the management: ``(chat, first message)``. The vendor's chat
        belongs to the vendor."""
        found = self._leaders_started_with(user, client_uid)
        if found:
            return found
        vendor = self._leaders_vendor_of(user)
        thread = self.sudo().create({"kind": "admin", "user_id": user.id, "vendor_id": vendor.id or False,
                                     "state": "new", "last_message_date": fields.Datetime.now()})
        return thread, thread._leaders_post_prepared("owner", user, prepared, client_uid)

    @api.model
    def _leaders_product_thread(self, user, tmpl, vendor):
        """The buyer's open chat about this product and seller, or an empty recordset. A chat whose answering side
        is no longer the right one (the vendor's contract changed) is put away: the next question starts a new one."""
        found = self.sudo().search([("kind", "=", "product"), ("user_id", "=", user.id), ("product_tmpl_id", "=", tmpl.id),
                                    ("vendor_id", "=", vendor.id or False), ("superseded", "=", False)], limit=1)
        if found and found.answered_by != found._leaders_current_responder():
            found.superseded = True
            return self.browse()
        return found

    @api.model
    def _leaders_start_product(self, user, tmpl, vendor, prepared, client_uid=None):
        """The buyer's first message about a product: opens the chat, or goes into the one that exists."""
        found = self._leaders_product_thread(user, tmpl, vendor)
        if found:
            return found, found._leaders_post_prepared("owner", user, prepared, client_uid)
        who = self._leaders_resolve(tmpl, vendor)
        vals = {"kind": "product", "user_id": user.id, "product_tmpl_id": tmpl.id, "vendor_id": vendor.id or False,
                "answered_by": who["answered_by"], "seller_type": who["seller_type"],
                "last_message_date": fields.Datetime.now()}
        try:
            with self.env.cr.savepoint():
                thread = self.sudo().create(vals)
        except IntegrityError:  # the same buyer sent the first message from two devices at once
            found = self._leaders_product_thread(user, tmpl, vendor)
            if not found:
                raise
            return found, found._leaders_post_prepared("owner", user, prepared, client_uid)
        return thread, thread._leaders_post_prepared("owner", user, prepared, client_uid)

    def _leaders_ask_vendor(self, user, text, files=None):
        """The management asks the vendor about the product of this chat. A new management chat with the vendor,
        already in progress, with the product's card and without the buyer's name or messages."""
        self.ensure_one()
        if self.kind != "product" or self.answered_by != "admin" or not self.vendor_id:
            raise UserError(_("There is no vendor to ask about this chat."))
        if not self._leaders_is_agent(user):
            raise UserError(_("You cannot write in this chat."))
        if not user.sudo().has_group(TYPE_GROUPS["vendors"]):
            raise UserError(_("You need access to the vendor chats to ask a vendor."))
        prepared = self._leaders_prepare(text, [(f[0], f[1]) for f in (files or [])])
        thread = self.sudo().create({
            "kind": "admin", "vendor_id": self.vendor_id.commercial_partner_id.id, "product_tmpl_id": self.product_tmpl_id.id,
            "source_thread_id": self.id, "state": "in_progress", "auto_replied": True,
            "last_message_date": fields.Datetime.now()})
        thread._leaders_post_prepared("admin", user, prepared)
        return thread

    # ------------------------------------------------------------------ what the apps get
    def _leaders_product_card(self):
        self.ensure_one()
        tmpl = self.product_tmpl_id.sudo()
        if not tmpl:
            return None
        from ..services.storefront import Storefront
        data = Storefront(self.env).product(tmpl, detail=False)
        card = {key: data[key] for key in ("id", "slug", "name", "image", "price", "rentPrice", "kind", "listing")
                if key in data}
        card["available"] = not self._leaders_closed_reason() if self.kind == "product" else bool(tmpl.active and tmpl.is_published)
        return card

    def _leaders_counterpart(self, party, viewer_arabic=False):
        """Who the person talks to, as the apps show it. A commission or rental product never gives the vendor away."""
        self.ensure_one()
        company = self.env.company.name or ""
        if party == "vendor":
            return {"type": "buyer", "name": self.user_id.sudo().partner_id.name or ""}
        if self.kind == "admin":
            return {"type": "admin", "name": _("Sparkfu Support")}
        if self.answered_by == "vendor":
            vendor = self.vendor_id.sudo()
            return {"type": "vendor", "name": vendor.vendor_store_name or vendor.name or ""}
        return {"type": "platform", "name": company}

    def _leaders_view(self, party, user, arabic, unread=None):
        """The chat as the apps and the portal show it to ``party``."""
        self.ensure_one()
        last = self.last_message_id.sudo()
        reason = self._leaders_closed_reason()
        data = {
            "id": str(self.id), "kind": self.kind, "counterpart": self._leaders_counterpart(party),
            "lastMessageAt": _iso(self.last_message_date or self.create_date), "createdAt": _iso(self.create_date),
            "unreadCount": (unread if unread is not None else self._leaders_unread(party)).get(self.id, 0),
            "readOnly": bool(reason), "canWrite": not reason,
        }
        if reason:
            data["readOnlyReason"] = {"closed": "closed", "superseded": "superseded"}.get(reason, "productUnavailable")
        if last:
            view = last._leaders_view(party, user, arabic)
            data["lastMessage"] = {"text": view["text"], "mine": view["mine"], "auto": view["auto"],
                                   "fileCount": len(view["files"]), "createdAt": view["createdAt"]}
        if self.kind == "admin":
            data["status"] = self.state
            data["title"] = _("Sparkfu Support")
        if self.product_tmpl_id:
            data["product"] = self._leaders_product_card()
            if self.kind == "product":
                data["title"] = data["product"]["name"] if data.get("product") else ""
        if self.kind == "product" and self.answered_by == "vendor" and party != "admin":
            data["monitored"] = True  # "Sparkfu management can view this chat"
        if party == "vendor":
            data["buyer"] = self.user_id.sudo().partner_id.name or ""
        return data


def _iso(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _chat_reason_text(reason):
    return {"closed": "This chat is closed. Start a new chat with management",
            "superseded": "This product is no longer available. The chat is read-only",
            "product_unavailable": "This product is no longer available. The chat is read-only"}[reason]


class LeadersChatMessage(models.Model):
    _name = "leaders.chat.message"
    _description = "Chat Message"
    _order = "id"

    thread_id = fields.Many2one("leaders.chat.thread", required=True, index=True, ondelete="cascade")
    side = fields.Selection([("owner", "Sender"), ("vendor", "Vendor"), ("admin", "Management"), ("system", "System")],
                            required=True, index=True)
    author_id = fields.Many2one("res.users", readonly=True, ondelete="set null",
                                help="Who really wrote it. Management staff are only known by name inside Odoo.")
    body = fields.Text()
    auto = fields.Boolean("Automatic reply")
    client_uid = fields.Char(index=True, help="The app's own id of the message: sending it twice saves it once.")
    attachment_ids = fields.Many2many("ir.attachment", "leaders_chat_message_attachment_rel", "message_id",
                                      "attachment_id", string="Files")

    _sql_constraints = [("client_uid_unique", "unique(thread_id, client_uid)", "This message was already sent.")]

    def _leaders_auto_text(self, arabic):
        params = self.env["ir.config_parameter"].sudo()
        if arabic:
            return params.get_param(PARAM_AUTO_AR) or AUTO_REPLY_AR
        return params.get_param(PARAM_AUTO_EN) or AUTO_REPLY_EN

    def _leaders_avatar_partner(self, party):
        """Whose picture goes next to the message for ``party``: the vendor's store, the buyer or the member of the
        vendor's staff, the member of the management (only to the management; the others see the company)."""
        self.ensure_one()
        thread = self.thread_id.sudo()
        if self.side == "system" or (self.side == "admin" and party != "admin"):
            return self.env.company.partner_id
        if self.side == "admin":
            return self.author_id.sudo().partner_id
        if self.side == "vendor":
            return thread.vendor_id
        return self.author_id.sudo().partner_id or thread.user_id.sudo().partner_id

    def _leaders_view(self, party, user, arabic, url_for=None, avatar_for=None):
        """One message for ``party``: ``mine``, who wrote it (by the name that party may know), text and files."""
        self.ensure_one()
        thread, vendor = self.thread_id.sudo(), self.thread_id.sudo().vendor_id
        company = self.env.company.name or ""
        side = self.side
        if side == "system":
            name, text = _("Sparkfu Support"), self._leaders_auto_text(arabic) if self.auto else (self.body or "")
        elif side == "admin":
            if party == "admin":
                name = "%s (%s)" % (company, self.author_id.sudo().name or "")
            else:
                name = _("Sparkfu Support") if thread.kind == "admin" else company
            text = self.body or ""
        elif side == "vendor":
            name = (vendor.vendor_store_name or vendor.name or "") if vendor else ""
            text = self.body or ""
        else:  # the buyer, or the owner of a management chat
            if thread.kind == "admin" and thread.vendor_id:
                name = self.author_id.sudo().partner_id.name or thread.owner_name
            else:
                name = self.author_id.sudo().partner_id.name or thread.owner_name
            text = self.body or ""
        files = [{"id": str(a.id), "name": a.name, "size": a.file_size or len(a.raw or b""), "mimeType": a.mimetype,
                  "isImage": (a.mimetype or "").startswith("image/"),
                  "url": url_for(a) if url_for else "/chat/files/%s" % a.id}
                 for a in self.attachment_ids.sudo()]
        return {"id": str(self.id), "mine": side == party, "senderName": name, "text": text, "files": files,
                "auto": bool(self.auto), "createdAt": _iso(self.create_date), "clientId": self.client_uid or None,
                "avatarUrl": avatar_for(self) if avatar_for else "/chat/avatars/%s" % self.id}


def _read_files(attachments):
    """What the person attached in the back office, as ``[(name, bytes)]``; the temporary attachments go."""
    files = [(a.name, base64.b64decode(a.datas or b"")) for a in attachments]
    attachments.unlink()  # the chat keeps its own copy once the message is checked and sent
    return files


class LeadersChatAskVendor(models.TransientModel):
    _name = "leaders.chat.ask.vendor"
    _description = "Ask the Vendor"

    thread_id = fields.Many2one("leaders.chat.thread", required=True, readonly=True)
    text = fields.Text("Message")
    attachment_ids = fields.Many2many("ir.attachment", "leaders_chat_ask_attachment_rel", "ask_id", "attachment_id",
                                      string="Files")

    def action_send(self):
        self.ensure_one()
        try:
            thread = self.thread_id._leaders_ask_vendor(self.env.user, self.text, _read_files(self.attachment_ids))
        except ChatError as error:
            raise UserError(_(error.message))
        return {"type": "ir.actions.act_window", "res_model": "leaders.chat.thread", "res_id": thread.id,
                "view_mode": "form", "target": "current"}
