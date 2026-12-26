"""Chat notifications.

A new message is told inside the platform and the app only (the list of the bell and a push), once for all the
unread messages of one chat; a person who has the chat open gets the message on the screen and nothing else. The
only email is the one after 24 hours without an answer, sent to whoever has to answer.
"""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.tools import html_escape

from .chat import NO_REPLY_HOURS, PARAM_ADMIN_EMAIL

_logger = logging.getLogger(__name__)

EVENT_MESSAGE = "chat_message"
EVENT_STATUS = "chat_status"
EVENT_STAFF = "chat_admin_message"


class LeadersChatNotify(models.AbstractModel):
    _name = "leaders.chat.notify"
    _description = "Chat notifications"

    # ------------------------------------------------------------------ who
    @api.model
    def _recipients(self, thread, party):
        """``(party, users)`` who has to hear about a message from ``party``; the management has no list of users."""
        if party == "owner":
            if thread.kind == "product" and thread.answered_by == "vendor":
                return "vendor", thread._leaders_vendor_users(thread.vendor_id)
            return "admin", self.env["res.users"]
        if thread.kind == "admin" and thread.vendor_id:
            return "owner", thread._leaders_vendor_users(thread.vendor_id)
        return "owner", thread.user_id.sudo().filtered("active")

    @api.model
    def _portal_url(self, thread, party):
        base = (self.env["ir.config_parameter"].sudo().get_param("web.base.url") or "").rstrip("/")
        if party == "vendor" or (thread.kind == "admin" and party == "owner" and thread.vendor_id):
            return "%s/my/vendor/messages/%s" % (base, thread.id)
        return ""

    # ------------------------------------------------------------------ a new message
    @api.model
    def _leaders_new_message(self, thread, message, sender_party):
        """Never raises: a notification must not stop the message."""
        try:
            with self.env.cr.savepoint():
                self._tell(thread, message, sender_party)
        except Exception:  # noqa: BLE001
            _logger.exception("Could not notify the chat message %s", message.id)

    @api.model
    def _tell(self, thread, message, sender_party):
        party, users = self._recipients(thread, sender_party)
        if party == "admin":
            self._alert_staff(thread, message)  # every message: a sound and a note on the screens that are open
            if thread.sudo().awaiting_since != message.create_date:
                return  # the push goes once for a batch of messages
            self._tell_staff(thread, message)
            return
        if not users:
            return
        if thread._leaders_is_watching(party):  # it is on their screen: no notification, and it is read
            thread.sudo().write({"%s_read_id" % party: message.id})
            return
        count = thread._leaders_unread(party).get(thread.id, 0)
        name = thread._leaders_counterpart(party)["name"]
        preview = self._preview(message)
        Push = self.env["leaders.push.message"]
        Entry = self.env["leaders.inbox.entry"].sudo()

        def texts_for(lang):
            rec = self.with_context(lang=Push._lang_code(lang))
            body = preview if count <= 1 else rec.env._("%(count)s new messages", count=count)
            return rec.env._("New message from %(name)s", name=name), body

        data = {"event": EVENT_MESSAGE, "model": "leaders.chat.thread", "id": str(thread.id), "kind": thread.kind}
        url = self._portal_url(thread, party)
        if url:
            data["portalUrl"] = url
        fresh = self.env["res.users"]
        entries = {}
        for user in users:
            entry = Entry.search([("user_id", "=", user.id), ("event", "=", EVENT_MESSAGE), ("res_model", "=", thread._name),
                                  ("res_id", "=", thread.id), ("read", "=", False)], limit=1)
            if entry:  # one notification for the chat; it only counts up
                title, body = texts_for("en")
                title_ar, body_ar = texts_for("ar")
                entry.write({"title": title, "body": body, "title_ar": title_ar, "body_ar": body_ar})
                entries[user.id] = entry
            else:
                fresh |= user
        if fresh:
            entries.update(Entry._leaders_record(fresh, EVENT_MESSAGE, thread, texts_for, data))
            if Push._leaders_enabled():
                devices = self.env["leaders.push.device"].sudo().search([("user_id", "in", fresh.ids)])
                Push._leaders_push(devices, EVENT_MESSAGE, texts_for, lambda device: dict(
                    data, **({"inboxId": str(entries[device.user_id.id].id)} if device.user_id.id in entries else {})))

    @api.model
    def _preview(self, message):
        text = " ".join((message.body or "").split())
        if not text and message.attachment_ids:
            text = self.env._("Attachment")
        return text if len(text) <= 80 else text[:79].rstrip() + "..."

    @api.model
    def _alert_staff(self, thread, message):
        """The people of the back office who read this kind of chat hear it at once, on any screen they have open."""
        thread = thread.sudo()
        kind = dict(thread._fields["chat_type"]._description_selection(self.env)).get(thread._leaders_type()) or ""
        for user in thread._leaders_staff_for(thread):
            rec = thread.with_user(user).with_context(lang=user.lang)
            self.env["bus.bus"]._sendone(user.partner_id, "leaders_chat/message", {
                "threadId": thread.id, "messageId": message.id, "type": thread._leaders_type(),
                "title": rec.env._("New chat message"),
                "name": thread.owner_name or "", "kind": kind, "text": self._preview(message)})

    @api.model
    def _tell_staff(self, thread, message):
        helpers = self.env["leaders.push.helpers"]
        helpers._lp_staff(thread, EVENT_STAFF, lambda r: (
            r.env._("New chat message"), "%s: %s" % (r.owner_name or "", self._preview(message))),
            {"model": thread._name, "id": str(thread.id)})

    # ------------------------------------------------------------------ the status changed
    @api.model
    def _leaders_status_changed(self, thread):
        try:
            with self.env.cr.savepoint():
                users = thread._leaders_vendor_users(thread.vendor_id) if thread.vendor_id else thread.user_id.sudo().filtered("active")
                if not users:
                    return
                Push = self.env["leaders.push.message"]
                def texts_for(lang):
                    rec = self.with_context(lang=Push._lang_code(lang))
                    return rec.env._("Your chat status is now: %(status)s", status=self._state_label(rec, thread.state)), ""

                data = {"event": EVENT_STATUS, "model": thread._name, "id": str(thread.id), "kind": thread.kind,
                        "status": thread.state}
                url = self._portal_url(thread, "owner")
                if url:
                    data["portalUrl"] = url
                entries = self.env["leaders.inbox.entry"].sudo()._leaders_record(users, EVENT_STATUS, thread, texts_for, data)
                if Push._leaders_enabled():
                    devices = self.env["leaders.push.device"].sudo().search([("user_id", "in", users.ids)])
                    Push._leaders_push(devices, EVENT_STATUS, texts_for, lambda device: dict(
                        data, **({"inboxId": str(entries[device.user_id.id].id)} if device.user_id.id in entries else {})))
        except Exception:  # noqa: BLE001
            _logger.exception("Could not notify the status of the chat %s", thread.id)

    @api.model
    def _state_label(self, rec, state):
        return {"new": rec.env._("New"), "in_progress": rec.env._("In progress"), "resolved": rec.env._("Resolved"),
                "closed": rec.env._("Closed")}.get(state, state)

    # ------------------------------------------------------------------ the email after 24 hours
    @api.model
    def _cron_no_reply(self):
        Thread = self.env["leaders.chat.thread"].sudo()
        limit = fields.Datetime.now() - timedelta(hours=NO_REPLY_HOURS)
        due = Thread.search([("awaiting_since", "!=", False), ("awaiting_since", "<=", limit), ("reminder_sent", "=", False)])
        for thread in due:
            if thread._leaders_closed_reason(for_mail=True):
                continue
            try:
                with self.env.cr.savepoint():
                    self._remind(thread)
            except Exception:  # noqa: BLE001
                _logger.exception("Could not send the no-reply email of the chat %s", thread.id)

    @api.model
    def _remind(self, thread):
        messages = self.env["leaders.chat.message"].sudo().search([
            ("thread_id", "=", thread.id), ("side", "=", "owner"), ("create_date", ">=", thread.awaiting_since)])
        if not messages:
            thread.reminder_sent = True
            return
        base = (self.env["ir.config_parameter"].sudo().get_param("web.base.url") or "").rstrip("/")
        if thread.kind == "product" and thread.answered_by == "vendor":
            targets = [(user.email_formatted or user.email, user.lang) for user in thread._leaders_vendor_users(thread.vendor_id)
                       if user.email]
            link = "%s/my/vendor/messages/%s" % (base, thread.id)
            sender = thread.user_id.sudo().partner_id.name or ""  # the vendor knows the buyer by name only
        else:
            address = (self.env["ir.config_parameter"].sudo().get_param(PARAM_ADMIN_EMAIL) or self.env.company.email or "").strip()
            targets = [(address, self.env.company.partner_id.lang)] if address else []
            action = "action_chat_admin_threads" if thread.kind == "admin" else "action_chat_product_threads"
            link = "%s/odoo/action-leaders_marketplace.%s/%s" % (base, action, thread.id)
            sender = thread.owner_name or ""
        if not targets:
            _logger.warning("Chat %s waits for an answer for %s hours and has nobody to tell by email", thread.id, NO_REPLY_HOURS)
            return
        product = thread.product_tmpl_id.sudo().display_name or ""
        for address, lang in targets:
            rec = self.with_context(lang=lang or "en_US")
            lines = []
            for message in messages:
                files = len(message.attachment_ids)
                text = html_escape(message.body or "")
                if files:
                    text += " (%s)" % rec.env._("%(count)s file(s) attached", count=files)
                lines.append("<li style=\"white-space:pre-wrap\">%s</li>" % text)
            if product:
                intro = rec.env._("%(name)s sent you a message about %(product)s. Open the chat to reply.",
                                  name=html_escape(sender), product=html_escape(product))
            else:
                intro = rec.env._("%(name)s sent you a message. Open the chat to reply.", name=html_escape(sender))
            body = ("<div><p>%s</p><ul>%s</ul><p><a href=\"%s\">%s</a></p></div>" % (
                intro, "".join(lines), link, rec.env._("Open the chat")))
            self.env["mail.mail"].sudo().create({
                "subject": rec.env._("A message has been waiting for your reply for 24 hours"),
                "body_html": body, "email_to": address, "auto_delete": False,
                "email_from": self.env.company.email_formatted or False}).send()
        thread.reminder_sent = True
