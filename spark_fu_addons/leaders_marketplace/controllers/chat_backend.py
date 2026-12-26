"""The conversation inside the form of a chat in the back office (SPK-FEAT-16): the people of the management read and
answer there, with no box to open. The two calls are used by the widget of the form."""
from werkzeug.exceptions import NotFound

from odoo import _, http
from odoo.http import request

from ..models.chat import _chat_reason_text as chat_text
from ..tools.chat import ChatError
from .chat_api import _int_id

SHOWN = 300  # the newest messages the screen holds


class ChatBackend(http.Controller):

    def _thread(self, thread_id):
        number = _int_id(thread_id)
        thread = request.env["leaders.chat.thread"].sudo().browse(number).exists() if number else None
        if not thread or thread._leaders_party_of(request.env.user) != "admin":
            raise NotFound()
        return thread

    def _url_for(self, attachment):
        return "/leaders/chat/file/%s" % attachment.id

    def _avatar_for(self, message):
        return "/leaders/chat/avatar/%s" % message.id

    def _state(self, thread, user):
        """What the box under the messages does: it writes, or it says why it cannot."""
        reason = thread._leaders_closed_reason()
        if not thread._leaders_is_agent(user):
            info = _("You can read this chat. Only the chat agents write in it.")
        elif not thread._leaders_admin_can_write():
            info = _("The vendor answers this chat from the vendor portal. You can read it; you cannot write in it.")
        elif reason:
            info = _(chat_text(reason))
        else:
            info = ""
        return {"canWrite": not info, "info": info, "status": thread.state or "", "type": thread._leaders_type()}

    @http.route("/leaders/chat/backend/poll", type="json", auth="user")
    def poll(self, thread_id, after=0):
        user = request.env.user
        thread = self._thread(thread_id)
        Message = request.env["leaders.chat.message"].sudo()
        after = after if isinstance(after, int) else 0
        if after:
            rows = Message.search([("thread_id", "=", thread.id), ("id", ">", after)], order="id")
        else:
            rows = Message.search([("thread_id", "=", thread.id)], order="id desc", limit=SHOWN).sorted("id")
        thread._leaders_mark_read("admin")  # it is open: what is in it is read
        arabic = (request.env.lang or "").startswith("ar")
        return dict(self._state(thread, user), messages=[m._leaders_view("admin", user, arabic, self._url_for, self._avatar_for) for m in rows])

    @http.route("/leaders/chat/backend/send", type="http", auth="user", methods=["POST"], csrf=True)
    def send(self, thread_id=None, text="", client_uid="", **kw):
        user = request.env.user
        thread = self._thread(thread_id)
        files = [(f.filename, f.read()) for f in request.httprequest.files.getlist("files") if f and f.filename]
        try:
            with request.env.cr.savepoint():
                message = thread._leaders_post("admin", user, text, files, client_uid or None)
        except ChatError as error:
            return request.make_json_response({"code": error.code, "message": _(error.message)}, status=error.status)
        arabic = (request.env.lang or "").startswith("ar")
        return request.make_json_response({"message": message._leaders_view("admin", user, arabic, self._url_for, self._avatar_for)}, status=201)
