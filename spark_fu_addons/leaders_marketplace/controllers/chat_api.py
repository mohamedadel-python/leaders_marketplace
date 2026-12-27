"""Chat endpoints of the website and the app (SPK-FEAT-16). Everything here is new; nothing that exists changes.

``GET /chat/summary``, ``GET /chat/threads``, ``POST /chat/threads``, ``GET /chat/product-contact``,
``GET /chat/threads/<id>`` (with ``after`` for polling), ``POST /chat/threads/<id>/messages`` and
``GET /chat/files/<id>`` and ``GET /chat/avatars/<message id>`` (the picture next to a message). The signed-in person only ever meets the chats they take part in; a chat of someone
else answers 404 as if it did not exist. The vendor's side of the product chats is in the vendor portal.
"""
import base64
import re

from odoo import http
from odoo.http import content_disposition, request
from odoo.tools.mimetypes import guess_mimetype

from ..services.storefront import Storefront, number
from ..tools import chat as chat_tools
from ..tools.auth_errors import AuthApiError, json_response, validation_error
from ..tools.chat import ChatError
from .auth_api import _cors_headers
from .storefront_common import bearer_user, json_body, rate_limit, storefront_api

DEFAULT_SIZE, MAX_SIZE = 20, 50
MESSAGE_PAGE = 50


def _arabic():
    return (request.httprequest.headers.get("Accept-Language") or "").lower().startswith("ar")


def _api_error(error):
    return AuthApiError(error.status, error.code, error.message, fields=error.fields, extra=error.extra)


def _read_input():
    """``(text, files, client id, body)`` of a JSON or a multipart request."""
    if (request.httprequest.content_type or "").startswith("multipart/"):
        form = request.httprequest.form
        sent = request.httprequest.files.getlist("files") or request.httprequest.files.getlist("files[]")
        if len(sent) > chat_tools.MAX_FILES:
            raise validation_error({"files": "Up to 5 files in a message"})
        files = [(item.filename or "file", item.read()) for item in sent]
        return form.get("text") or "", files, _client_id(form.get("clientId")), form.to_dict()
    body = json_body()
    text = body.get("text")
    if text is not None and not isinstance(text, str):
        raise validation_error({"text": "Must be text."})
    client = body.get("clientId")
    return text or "", [], _client_id(client), body


def _client_id(value):
    """The id the app gave to a message it sends; letters, digits, dash and underscore only."""
    return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) else ""


def _int_id(value):
    """A plain database id from the url or the query, or None."""
    text = str(value or "")
    return int(text) if re.fullmatch(r"[0-9]{1,12}", text) else None


def _threads_of(user):
    return request.env["leaders.chat.thread"].sudo().search(
        request.env["leaders.chat.thread"]._leaders_visible_domain(user, "owner"), limit=1000)._leaders_newest_first()


def _thread(user, thread_id):
    """The chat of this person, or 404 (also when the chat belongs to someone else)."""
    number = _int_id(thread_id)
    thread = request.env["leaders.chat.thread"].sudo().browse(number).exists() if number else None
    if not thread or thread._leaders_party_of(user) != "owner":
        raise AuthApiError(404, "not_found", "Not found.")
    return thread


def _page(params):
    errors = {}
    page = number(params.get("page")) if params.get("page") else 1
    size = number(params.get("pageSize")) if params.get("pageSize") else DEFAULT_SIZE
    if page is None or int(page) != page or page < 1:
        errors["page"] = "Must be 1 or more."
    if size is None or int(size) != size or not 1 <= size <= MAX_SIZE:
        errors["pageSize"] = "pageSize must be between 1 and %s." % MAX_SIZE
    if errors:
        raise validation_error(errors)
    return int(page), int(size)


def _product(ref):
    """The visible product named by its id or its slug."""
    store = Storefront(request.env)
    ref = str(ref or "").strip()
    if not ref:
        raise validation_error({"productId": "Required."})
    domain = [("id", "=", _int_id(ref))] if _int_id(ref) else [("leaders_slug", "=", ref)]
    tmpl = store.Template.search(store.base_domain() + domain, limit=1)
    if not tmpl:
        raise AuthApiError(404, "not_found", "Product not found.")
    return tmpl


def _seller(tmpl, offer_id):
    """The vendor the buyer is asking (empty: the platform's own product)."""
    Offer = request.env["leaders.marketplace.offer"].sudo()
    offer_id = str(offer_id or "").strip()
    if offer_id == "platform":
        return request.env["res.partner"]
    if offer_id:
        offer = Offer.browse(_int_id(offer_id)).exists() if _int_id(offer_id) else Offer
        if not offer or offer.product_tmpl_id != tmpl or offer.state != "active" or not offer.active:
            raise validation_error({"offerId": "This offer is not available."})
        return offer.vendor_id.commercial_partner_id
    return tmpl.marketplace_vendor_id.commercial_partner_id


def _owns(user, tmpl):
    """The person works for the vendor that sells this product: the button is not theirs."""
    Thread = request.env["leaders.chat.thread"]
    vendor = Thread._leaders_vendor_of(user)
    if not vendor:
        return False
    sellers = tmpl.sudo().marketplace_owner_vendor_id | tmpl.sudo().marketplace_offer_ids.filtered(
        lambda o: o.state == "active" and o.active).vendor_id
    return vendor in sellers.commercial_partner_id


class StorefrontChat(http.Controller):

    # ------------------------------------------------------------------ the lists
    @http.route("/chat/summary", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False, save_session=False)
    @storefront_api(["GET"])
    def summary(self, cors, **kw):
        rate_limit("sf_chat", 600)
        user = bearer_user(required=True)
        threads = _threads_of(user)
        unread = threads._leaders_unread("owner")
        admin = sum(n for t, n in unread.items() if threads.browse(t).kind == "admin")
        product = sum(unread.values()) - admin
        body = {"unreadCount": admin + product, "adminUnreadCount": admin, "productUnreadCount": product}
        params = request.env["ir.config_parameter"].sudo()
        hours = params.get_param("leaders_marketplace.chat_working_hours_%s" % ("ar" if _arabic() else "en")) or \
            params.get_param("leaders_marketplace.chat_working_hours_en")
        if hours:
            body["workingHours"] = hours
        return json_response(body, 200, cors)

    @http.route("/chat/threads", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False, save_session=False)
    @storefront_api(["GET"])
    def threads(self, cors, **kw):
        rate_limit("sf_chat", 600)
        user = bearer_user(required=True)
        params = request.httprequest.args
        kind, flt = params.get("kind"), params.get("filter") or "all"
        errors = {}
        if kind not in ("admin", "product"):
            errors["kind"] = "kind must be admin or product."
        if flt not in ("all", "unread", "read"):
            errors["filter"] = "filter must be all, unread or read."
        page, size = _page(params) if not errors else (1, DEFAULT_SIZE)
        if errors:
            raise validation_error(errors)
        threads = _threads_of(user).filtered(lambda t: t.kind == kind)
        unread = threads._leaders_unread("owner")
        total_unread = sum(unread.values())
        if flt == "unread":
            threads = threads.filtered(lambda t: unread.get(t.id))
        elif flt == "read":
            threads = threads.filtered(lambda t: not unread.get(t.id))
        shown = threads[(page - 1) * size:page * size]
        arabic = _arabic()
        return json_response({"items": [t._leaders_view("owner", user, arabic, unread) for t in shown],
                              "totalCount": len(threads), "page": page, "pageSize": size,
                              "unreadCount": total_unread}, 200, cors)

    # ------------------------------------------------------------------ the product button
    @http.route("/chat/product-contact", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False, save_session=False)
    @storefront_api(["GET"])
    def product_contact(self, cors, **kw):
        """What the button of the product page says and does. A visitor is told to sign in first."""
        rate_limit("sf_chat", 600)
        user = bearer_user(required=False)
        params = request.httprequest.args
        tmpl = _product(params.get("productId"))
        vendor = _seller(tmpl, params.get("offerId"))
        Thread = request.env["leaders.chat.thread"]
        who = Thread._leaders_resolve(tmpl, vendor)
        by_vendor = who["answered_by"] == "vendor"
        store_name = (vendor.vendor_store_name or vendor.name or "") if by_vendor else request.env.company.name
        body = {"answeredBy": who["answered_by"],
                "buttonKey": "chat.btn.vendor" if by_vendor else "chat.btn.admin",
                "buttonLabel": ("تواصل مع المورد" if by_vendor else "اسأل سباركفو") if _arabic()
                else ("Contact vendor" if by_vendor else "Ask Sparkfu"),
                "counterpart": {"type": "vendor" if by_vendor else "platform", "name": store_name},
                "canContact": True, "requiresLogin": user is None}
        card = Storefront(request.env).product(tmpl, detail=False)
        body["product"] = {key: card[key] for key in ("id", "slug", "name", "image", "price", "rentPrice", "kind", "listing")
                           if key in card}
        if user is not None:
            if _owns(user, tmpl):
                body.update(canContact=False, reason="ownProduct")
            else:
                found = Thread._leaders_product_thread(user, tmpl, vendor)
                if found:
                    body["threadId"] = str(found.id)
                    reason = found._leaders_closed_reason()
                    if reason:
                        body.update(readOnly=True, readOnlyReason="productUnavailable" if reason != "superseded" else "superseded")
        return json_response(body, 200, cors)

    # ------------------------------------------------------------------ start a chat
    @http.route("/chat/threads", type="http", auth="public", methods=["POST", "OPTIONS"], csrf=False, save_session=False)
    @storefront_api(["POST"])
    def start(self, cors, **kw):
        rate_limit("sf_chat", 600)
        user = bearer_user(required=True)
        text, files, client, body = _read_input()
        kind = body.get("kind")
        if kind not in ("admin", "product"):
            raise validation_error({"kind": "kind must be admin or product."})
        Thread = request.env["leaders.chat.thread"]
        try:
            prepared = Thread._leaders_prepare(text, files)
            with request.env.cr.savepoint():  # a chat that cannot take its first message is not kept
                if kind == "admin":
                    found = Thread._leaders_started_with(user, client)
                    thread, message = found or Thread._leaders_start_admin(user, prepared, client)
                    created = not found  # the same first message sent again is the same chat
                else:
                    tmpl = _product(body.get("productId"))
                    vendor = _seller(tmpl, body.get("offerId"))
                    if _owns(user, tmpl):
                        raise AuthApiError(403, "own_product", "You cannot write about your own product.")
                    existing = Thread._leaders_product_thread(user, tmpl, vendor)
                    if not existing and Thread._leaders_unavailable(tmpl, vendor):
                        raise AuthApiError(409, "product_unavailable",
                                           "This product is no longer available. The chat is read-only")
                    thread, message = Thread._leaders_start_product(user, tmpl, vendor, prepared, client)
                    created = not existing
        except ChatError as error:
            raise _api_error(error)
        arabic = _arabic()
        last = thread.last_message_id.sudo()
        out = {"thread": thread._leaders_view("owner", user, arabic), "message": message._leaders_view("owner", user, arabic)}
        if last.side == "system":
            out["autoReply"] = last._leaders_view("owner", user, arabic)
        return json_response(out, 201 if created else 200, cors)

    # ------------------------------------------------------------------ one chat
    @http.route("/chat/threads/<string:thread_id>", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False,
                save_session=False)
    @storefront_api(["GET"])
    def thread(self, cors, thread_id, **kw):
        """The messages of a chat, the last ones first loaded; ``after=<message id>`` gives what is new (polling),
        ``before=<message id>`` what came earlier. Opening the chat reads it."""
        rate_limit("sf_chat", 1200)
        user = bearer_user(required=True)
        thread = _thread(user, thread_id)
        params = request.httprequest.args
        errors = {}
        for key in ("after", "before"):
            if params.get(key) and not params.get(key).isdigit():
                errors[key] = "Must be a message id."
        limit = number(params.get("limit")) if params.get("limit") else MESSAGE_PAGE
        if limit is None or int(limit) != limit or not 1 <= limit <= 100:
            errors["limit"] = "limit must be between 1 and 100."
        if errors:
            raise validation_error(errors)
        limit = int(limit)
        Message = request.env["leaders.chat.message"].sudo()
        domain = [("thread_id", "=", thread.id)]
        if params.get("after"):
            domain.append(("id", ">", int(params["after"])))
            rows = Message.search(domain, order="id", limit=limit)
            more = False
        else:
            if params.get("before"):
                domain.append(("id", "<", int(params["before"])))
            rows = Message.search(domain, order="id desc", limit=limit + 1)
            more = len(rows) > limit
            rows = rows[:limit].sorted("id")
        thread._leaders_mark_read("owner")
        arabic = _arabic()
        out = {"thread": thread._leaders_view("owner", user, arabic),
               "messages": [m._leaders_view("owner", user, arabic) for m in rows], "hasMore": more}
        hours = request.env["ir.config_parameter"].sudo().get_param(
            "leaders_marketplace.chat_working_hours_%s" % ("ar" if arabic else "en"))
        if thread.kind == "admin" and hours:
            out["workingHours"] = hours
        return json_response(out, 200, cors)

    @http.route("/chat/threads/<string:thread_id>/messages", type="http", auth="public", methods=["POST", "OPTIONS"],
                csrf=False, save_session=False)
    @storefront_api(["POST"])
    def send(self, cors, thread_id, **kw):
        rate_limit("sf_chat", 600)
        user = bearer_user(required=True)
        thread = _thread(user, thread_id)
        text, files, client, _body = _read_input()
        try:
            with request.env.cr.savepoint():
                message = thread._leaders_post("owner", user, text, files, client)
        except ChatError as error:
            raise _api_error(error)
        arabic = _arabic()
        return json_response({"message": message._leaders_view("owner", user, arabic),
                              "thread": thread._leaders_view("owner", user, arabic)}, 201, cors)

    # ------------------------------------------------------------------ files
    @http.route("/chat/files/<string:file_id>", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False,
                save_session=False)
    @storefront_api(["GET"])
    def file(self, cors, file_id, **kw):
        rate_limit("sf_chat", 1200)
        user = bearer_user(required=True)
        attachment = request.env["ir.attachment"].sudo().browse(_int_id(file_id)).exists() if _int_id(file_id) else None
        message = request.env["leaders.chat.message"].sudo().search([("attachment_ids", "in", attachment.ids)], limit=1) \
            if attachment else None
        if not message or message.thread_id._leaders_party_of(user) != "owner":
            raise AuthApiError(404, "not_found", "Not found.")
        return file_response(attachment, cors)


    @http.route("/chat/avatars/<string:message_id>", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False,
                save_session=False)
    @storefront_api(["GET"])
    def avatar(self, cors, message_id, **kw):
        rate_limit("sf_chat", 1200)
        user = bearer_user(required=True)
        message = request.env["leaders.chat.message"].sudo().browse(_int_id(message_id)).exists() if _int_id(message_id) else None
        if not message or message.thread_id._leaders_party_of(user) != "owner":
            raise AuthApiError(404, "not_found", "Not found.")
        return avatar_response(message, "owner", cors)


def avatar_response(message, party, cors=None):
    """The picture next to a message; the placeholder with the initials when the person has none."""
    data = base64.b64decode(message._leaders_avatar_partner(party).sudo().avatar_128 or b"")
    mimetype = "image/svg+xml" if b"<svg" in data[:300] else guess_mimetype(data, default="image/png")
    headers = [("Content-Type", mimetype), ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "private, max-age=300"),
               ("Content-Security-Policy", "sandbox")]
    headers.extend(cors or _cors_headers() or [])
    return request.make_response(data, headers)


def file_response(attachment, cors=None):
    """The bytes of a chat file: shown in the browser when it is a picture, downloaded otherwise."""
    mimetype = attachment.mimetype or "application/octet-stream"
    headers = [("Content-Type", mimetype), ("X-Content-Type-Options", "nosniff"), ("Cache-Control", "private, max-age=0"),
               ("Content-Security-Policy", "sandbox"),
               ("Content-Disposition", content_disposition(attachment.name) if not mimetype.startswith("image/")
                else content_disposition(attachment.name).replace("attachment", "inline", 1))]
    headers.extend(cors or _cors_headers() or [])
    return request.make_response(attachment.raw or b"", headers)
