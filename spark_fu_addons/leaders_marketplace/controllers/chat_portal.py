"""Chat in the vendor portal (SPK-FEAT-16): the questions of buyers on the vendor's products, and the vendor's chats with
the management. The same management chats are in the website and the app. A product the vendor sells under the
platform's name (commission, rental) never shows here."""
import json

from werkzeug.exceptions import NotFound

from odoo import _, http
from odoo.http import request

from ..tools import chat as chat_tools
from ..tools.chat import ChatError
from .chat_api import avatar_response, file_response
from .portal import MarketplacePortal

FILTERS = ("all", "unread", "read")


class VendorChatPortal(http.Controller):

    # ------------------------------------------------------------------ helpers
    def _vendor(self):
        return MarketplacePortal()._require_vendor(allow_frozen=True)

    def _arabic(self):
        return (request.env.lang or "").startswith("ar")

    def _thread(self, thread_id):
        """The chat, for a vendor who takes part in it: a buyer's question on their product, or their management
        chat. A buyer's own question as a buyer is not here."""
        thread = request.env["leaders.chat.thread"].sudo().browse(thread_id).exists()
        party = thread._leaders_party_of(request.env.user) if thread else None
        if not thread or party is None or (thread.kind == "product") != (party == "vendor"):
            raise NotFound()
        return thread, party

    def _url_for(self, attachment):
        return "/leaders/chat/file/%s" % attachment.id

    def _avatar_for(self, message):
        return "/leaders/chat/avatar/%s" % message.id

    # ------------------------------------------------------------------ pages
    @http.route("/my/vendor/messages", type="http", auth="user", website=True)
    def messages(self, **kw):
        vendor = self._vendor()
        user = request.env.user
        Thread = request.env["leaders.chat.thread"].sudo()
        flt = kw.get("filter") if kw.get("filter") in FILTERS else "all"
        questions = Thread.search(Thread._leaders_visible_domain(user, "vendor"), limit=500)._leaders_newest_first()
        q_unread = questions._leaders_unread("vendor")
        shown = questions if flt == "all" else questions.filtered(
            lambda t: bool(q_unread.get(t.id)) == (flt == "unread"))
        admin = Thread.search([("kind", "=", "admin"), ("vendor_id", "=", vendor.id)], limit=200)._leaders_newest_first()
        a_unread = admin._leaders_unread("owner")
        params = request.env["ir.config_parameter"].sudo()
        hours = params.get_param("leaders_marketplace.chat_working_hours_%s" % ("ar" if self._arabic() else "en"))
        return MarketplacePortal()._vendor_render("leaders_marketplace.portal_vendor_messages", {
            "vendor": vendor, "questions": shown, "q_unread": q_unread, "q_total": len(questions),
            "q_unread_total": sum(q_unread.values()), "lm_flt": flt, "admin_chats": admin, "a_unread": a_unread,
            "working_hours": hours, "states": dict(Thread._fields["state"].selection)})

    @http.route("/my/vendor/messages/unread", type="http", auth="user", website=True, methods=["GET"])
    def unread(self, **kw):
        """The number in the menu, asked every few seconds by the pages of the portal."""
        self._vendor()
        return request.make_json_response({"unread": request.env["leaders.portal.nav"]._leaders_chat_unread(),
                                           "text": _("New message")})

    @http.route("/my/vendor/messages/new", type="http", auth="user", website=True, methods=["GET"])
    def new(self, **kw):
        vendor = self._vendor()
        return MarketplacePortal()._vendor_render("leaders_marketplace.portal_vendor_chat_new", {
            "vendor": vendor, "error": kw.get("error"), "max_text": chat_tools.MAX_TEXT})

    @http.route("/my/vendor/messages/new", type="http", auth="user", website=True, methods=["POST"], csrf=True)
    def create(self, **post):
        vendor = self._vendor()
        Thread = request.env["leaders.chat.thread"]
        files = [(f.filename, f.read()) for f in request.httprequest.files.getlist("files") if f and f.filename]
        try:
            with request.env.cr.savepoint():
                prepared = Thread._leaders_prepare(post.get("text"), files)
                thread, _message = Thread._leaders_start_admin(request.env.user, prepared, post.get("client_uid"))
        except ChatError as error:
            return MarketplacePortal()._vendor_render("leaders_marketplace.portal_vendor_chat_new", {
                "vendor": vendor, "error": _(error.message), "max_text": chat_tools.MAX_TEXT,
                "text": post.get("text")})
        return request.redirect("/my/vendor/messages/%s" % thread.id)

    @http.route("/my/vendor/messages/<int:thread_id>", type="http", auth="user", website=True)
    def conversation(self, thread_id, **kw):
        vendor = self._vendor()
        thread, party = self._thread(thread_id)
        thread._leaders_mark_read(party)
        arabic = self._arabic()
        messages = [m._leaders_view(party, request.env.user, arabic, self._url_for, self._avatar_for)
                    for m in thread.chat_message_ids.sorted("id")]
        view = thread._leaders_view(party, request.env.user, arabic)
        hours = request.env["ir.config_parameter"].sudo().get_param(
            "leaders_marketplace.chat_working_hours_%s" % ("ar" if arabic else "en"))
        return MarketplacePortal()._vendor_render("leaders_marketplace.portal_vendor_chat", {
            "vendor": vendor, "thread": thread, "party": party, "view": view, "messages": messages,
            "last_id": messages[-1]["id"] if messages else "0", "working_hours": hours if thread.kind == "admin" else "",
            "max_text": chat_tools.MAX_TEXT, "max_files": chat_tools.MAX_FILES,
            "states": dict(thread._fields["state"].selection)})

    # ------------------------------------------------------------------ the two calls of the page
    @http.route("/my/vendor/messages/<int:thread_id>/poll", type="http", auth="user", website=True, methods=["GET"])
    def poll(self, thread_id, after="0", **kw):
        self._vendor()
        thread, party = self._thread(thread_id)
        after = int(after) if str(after).isdigit() else 0
        rows = request.env["leaders.chat.message"].sudo().search([("thread_id", "=", thread.id), ("id", ">", after)], order="id")
        thread._leaders_mark_read(party)
        arabic = self._arabic()
        return request.make_json_response({
            "messages": [m._leaders_view(party, request.env.user, arabic, self._url_for, self._avatar_for) for m in rows],
            "thread": thread._leaders_view(party, request.env.user, arabic)})

    @http.route("/my/vendor/messages/<int:thread_id>/send", type="http", auth="user", website=True, methods=["POST"], csrf=True)
    def send(self, thread_id, **post):
        self._vendor()
        thread, party = self._thread(thread_id)
        files = [(f.filename, f.read()) for f in request.httprequest.files.getlist("files") if f and f.filename]
        try:
            with request.env.cr.savepoint():
                message = thread._leaders_post(party, request.env.user, post.get("text"), files, post.get("client_uid"))
        except ChatError as error:
            return request.make_json_response({"code": error.code, "message": _(error.message),
                                               "reason": error.extra.get("reason")}, status=error.status)
        arabic = self._arabic()
        return request.make_json_response({
            "message": message._leaders_view(party, request.env.user, arabic, self._url_for, self._avatar_for),
            "thread": thread._leaders_view(party, request.env.user, arabic)}, status=201)

    # ------------------------------------------------------------------ files (the portal and the back office)
    @http.route("/leaders/chat/file/<int:attachment_id>", type="http", auth="user")
    def file(self, attachment_id, **kw):
        attachment = request.env["ir.attachment"].sudo().browse(attachment_id).exists()
        message = request.env["leaders.chat.message"].sudo().search([("attachment_ids", "in", attachment.ids)], limit=1) \
            if attachment else None
        if not message or message.thread_id._leaders_party_of(request.env.user) is None:
            raise NotFound()
        return file_response(attachment)

    @http.route("/leaders/chat/avatar/<int:message_id>", type="http", auth="user")
    def avatar(self, message_id, **kw):
        message = request.env["leaders.chat.message"].sudo().browse(message_id).exists()
        party = message.thread_id._leaders_party_of(request.env.user) if message else None
        if not message or party is None:
            raise NotFound()
        return avatar_response(message, party)
