"""Chat (SPK-FEAT-16): management chats, product chats, the vendor portal, files, notifications, the 24 hour email."""
import io
import json
import re
import struct
import zipfile
from datetime import timedelta

from odoo import Command, fields
from odoo.tools import email_normalize
from odoo.tests import tagged
from odoo.tests.common import HttpCase, TransactionCase

from odoo.addons.leaders_marketplace.tools import chat as chat_tools
from odoo.addons.leaders_marketplace.tools.auth_tokens import encode_access_token
from odoo.addons.leaders_marketplace.tools.chat import ChatError

PASSWORD = "Secret123"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
PDF = b"%PDF-1.4\n" + b"0" * 64
JPG = b"\xff\xd8\xff\xe0" + b"0" * 64


def _zip(*names):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name in names:
            archive.writestr(name, b"x")
    return out.getvalue()


@tagged("post_install", "-at_install")
class TestChatFiles(TransactionCase):

    def test_allowed_files_are_known_by_their_content(self):
        for name, data, mimetype in (("a.png", PNG, "image/png"), ("a.JPG", JPG, "image/jpeg"), ("b.pdf", PDF, "application/pdf"),
                                     ("c.docx", _zip("word/document.xml"), None), ("d.xlsx", _zip("xl/workbook.xml"), None),
                                     ("e.doc", chat_tools.OLE + b"0" * 32, "application/msword")):
            checked, found = chat_tools.inspect(name, data)
            self.assertEqual(checked, name)
            if mimetype:
                self.assertEqual(found, mimetype)

    def test_old_office_files_with_macros_are_refused(self):
        data = chat_tools.OLE + b"0" * 32 + "VBA".encode("utf-16-le") + b"0" * 16
        with self.assertRaises(ChatError) as caught:
            chat_tools.inspect("m.doc", data)
        self.assertEqual(caught.exception.code, "file_type")

    def test_other_files_are_refused(self):
        for name, data, code in (
                ("run.exe", b"MZ" + b"0" * 64, "file_type"),
                ("photo.png", PDF, "file_type"),  # the name lies
                ("macro.docx", _zip("word/document.xml", "word/vbaProject.bin"), "file_type"),
                ("video.mp4", b"\x00\x00\x00\x18ftypmp42" + b"0" * 64, "file_type"),
                ("empty.pdf", b"", "file_type"),
                ("big.pdf", PDF + b"0" * chat_tools.MAX_FILE_BYTES, "file_too_big")):
            with self.assertRaises(ChatError, msg=name) as caught:
                chat_tools.inspect(name, data)
            self.assertEqual(caught.exception.code, code, name)

    def test_file_name_is_cleaned(self):
        self.assertEqual(chat_tools.clean_name("../../etc/pass<wd>.png"), "pass" + "wd" + ".png")
        self.assertEqual(chat_tools.clean_name(""), "file")


@tagged("post_install", "-at_install")
class TestChat(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        params = env["ir.config_parameter"].sudo()
        params.set_param("leaders_marketplace.auth_cookie_secure", "False")
        params.set_param("leaders_marketplace.platform_sells_products", "1")
        env.company.email = "info@spark.example"
        cls.brand = env["leaders.brand"].create({"name": "ChatBrand"})
        cls.model = env["leaders.equipment.model"].create({"name": "CH-1"})
        cls.filters = env.ref("leaders_marketplace.leaders_categ_filters")
        cls.gen = env.ref("leaders_marketplace.leaders_categ_generators")
        env["product.template"].search([("leaders_kind", "!=", False)]).write({"is_published": False})

        def vendor(name, contract):
            partner = env["res.partner"].create({
                "name": name, "vendor_store_name": name + " Store", "is_marketplace_vendor": True,
                "vendor_state": "approved", "leaders_contract_model": contract})
            return partner

        def person(vendor_partner, name, group):
            contact = env["res.partner"].create({"name": name, "email": "%s@chat.example" % name.lower().replace(" ", "."),
                                                 "parent_id": vendor_partner.id, "type": "contact"})
            return env["res.users"].with_context(no_reset_password=True).create({
                "name": name, "login": contact.email, "email": contact.email, "password": PASSWORD,
                "partner_id": contact.id, "groups_id": [Command.set([env.ref(group).id])]})

        cls.v_sub = vendor("Subco", "subscription")
        cls.v_comm = vendor("Commco", "commission")
        cls.v_free = vendor("Freeco", False)
        cls.owner_sub = person(cls.v_sub, "Sub Owner", "leaders_marketplace.group_vendor_owner")
        cls.staff_sub = person(cls.v_sub, "Sub Staff", "leaders_marketplace.group_vendor_staff")
        cls.owner_comm = person(cls.v_comm, "Comm Owner", "leaders_marketplace.group_vendor_owner")
        cls.owner_free = person(cls.v_free, "Free Owner", "leaders_marketplace.group_vendor_owner")

        def buyer(name):
            return env["res.users"].with_context(no_reset_password=True).create({
                "name": name, "login": name.lower() + "@buyer.example", "email": name.lower() + "@buyer.example",
                "password": PASSWORD, "groups_id": [Command.set([env.ref("base.group_portal").id])]})
        cls.alice, cls.bob = buyer("Alice"), buyer("Bob")
        cls.alice.partner_id.phone = "+201005550199"
        cls.agent = env.ref("base.user_admin")
        cls.viewer = env["res.users"].create({
            "name": "Chat Viewer", "login": "viewer@chat.example",
            "groups_id": [Command.set([env.ref("leaders_marketplace.group_chat_viewer").id])]})

        def part(name, owner, **vals):
            return env["product.template"].create(dict({
                "name": name, "public_categ_ids": [(6, 0, cls.filters.ids)], "leaders_brand_id": cls.brand.id,
                "leaders_source_id": env.ref("leaders_marketplace.leaders_source_turkey").id, "leaders_condition": "new",
                "leaders_part_number": "CH" + name[-3:], "leaders_compatible_model_ids": [(6, 0, cls.model.ids)],
                "list_price": 320, "marketplace_state": "published", "is_published": True,
                "marketplace_owner_vendor_id": owner.id if owner else False}, **vals))
        cls.p_sub = part("Part Sub 001", cls.v_sub)
        cls.p_comm = part("Part Comm 002", cls.v_comm)
        cls.p_free = part("Part Free 003", cls.v_free)
        cls.p_plat = part("Part Plat 004", None)
        cls.rent = env["product.template"].create({
            "name": "Chat Generator", "public_categ_ids": [(6, 0, cls.gen.ids)], "leaders_brand_id": cls.brand.id,
            "leaders_source_id": env.ref("leaders_marketplace.leaders_source_china").id, "leaders_condition": "used",
            "leaders_capacity": 150, "leaders_capacity_unit": "kva", "leaders_model_id": cls.model.id,
            "leaders_energy_id": env.ref("leaders_marketplace.leaders_energy_diesel").id, "leaders_hours": 3000,
            "leaders_year": 2019, "leaders_engine_size": 8.8, "leaders_city": "cairo", "leaders_rentable": True,
            "leaders_rent_price_day": 2000, "list_price": 1850000, "leaders_inspected": True,
            "marketplace_state": "published", "is_published": True, "marketplace_owner_vendor_id": cls.v_sub.id})
        env.flush_all()

    # ------------------------------------------------------------------ helpers
    def token(self, user):
        return encode_access_token(self.env, user)

    def call(self, method, path, user=None, body=None, files=None, data=None, lang=None):
        headers = {}
        if user:
            headers["Authorization"] = "Bearer %s" % self.token(user)
        if lang:
            headers["Accept-Language"] = lang
        url = self.base_url() + path
        if files is not None or data is not None:
            r = self.opener.request(method, url, headers=headers, files=files, data=data)
        else:
            if body is not None:
                headers["Content-Type"] = "application/json"
            r = self.opener.request(method, url, headers=headers, data=json.dumps(body) if body is not None else None)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, r.content

    def ask(self, user, tmpl, text="Is it available?", **extra):
        return self.call("POST", "/chat/threads", user, dict({"kind": "product", "productId": str(tmpl.id), "text": text}, **extra))

    def Thread(self):
        return self.env["leaders.chat.thread"]

    def agent_reply(self, thread, text="Yes", files=None):
        return thread._leaders_post("admin", self.agent, text, files)

    # ------------------------------------------------------------------ management chats
    def test_management_chat_status_and_one_automatic_reply(self):
        status, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "Hello"})
        self.assertEqual(status, 201, body)
        self.assertEqual((body["thread"]["kind"], body["thread"]["status"]), ("admin", "new"))
        self.assertTrue(body["autoReply"]["auto"])
        self.assertIn("received your message", body["autoReply"]["text"])
        tid = body["thread"]["id"]
        thread = self.Thread().browse(int(tid))
        self.assertEqual(thread.state, "new")
        # a second message: no second automatic reply, and the automatic reply is no answer
        status, sent = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "Anyone?"})
        self.assertEqual(status, 201, sent)
        self.assertEqual(len(thread.chat_message_ids.filtered("auto")), 1)
        self.assertEqual(thread.state, "new")
        self.assertTrue(thread.awaiting_since)
        # the management answers: in progress, nothing awaits
        self.agent_reply(thread, "How can we help?")
        self.assertEqual(thread.state, "in_progress")
        self.assertFalse(thread.awaiting_since)
        # resolved: the person can still write, and the chat is in progress again
        thread._leaders_set_state("resolved", self.agent)
        _s, view = self.call("GET", "/chat/threads/%s" % tid, self.alice)
        self.assertEqual(view["thread"]["status"], "resolved")
        self.assertTrue(view["thread"]["canWrite"])
        status, _sent = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "Still not solved"})
        self.assertEqual(status, 201)
        self.assertEqual(thread.state, "in_progress")
        self.assertEqual(len(thread.chat_message_ids.filtered("auto")), 1)  # not repeated on reopening
        # closed: nobody writes, the user starts a new chat
        thread._leaders_set_state("closed", self.agent)
        status, err = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "Hi?"})
        self.assertEqual((status, err["code"], err["reason"]), (409, "chat_closed", "closed"))
        self.assertEqual(thread.chat_message_ids.filtered(lambda m: m.body == "Hi?").ids, [])
        with self.assertRaises(ChatError):
            self.agent_reply(thread)  # the management cannot either, before it changes the status
        _s, view = self.call("GET", "/chat/threads/%s" % tid, self.alice)
        self.assertEqual((view["thread"]["readOnly"], view["thread"]["readOnlyReason"]), (True, "closed"))
        status, second = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "Another topic"})
        self.assertEqual((status, second["thread"]["status"]), (201, "new"))
        self.assertNotEqual(second["thread"]["id"], tid)
        self.assertEqual(thread.state, "closed")
        self.assertTrue(thread.state_changed_by and thread.state_changed_on)

    def test_a_chat_with_the_management_is_not_a_support_ticket(self):
        tickets = self.env["leaders.contact.request"].search_count([]) if "leaders.contact.request" in self.env else 0
        self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "Hello"})
        if "leaders.contact.request" in self.env:
            self.assertEqual(self.env["leaders.contact.request"].search_count([]), tickets)

    def test_the_user_cannot_change_the_status(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "Hello"})
        thread = self.Thread().browse(int(body["thread"]["id"]))
        for payload in ({"status": "closed"}, {"state": "closed"}):
            self.call("POST", "/chat/threads/%s/messages" % thread.id, self.alice, dict(payload, text="x"))
        self.assertEqual(thread.state, "new")

    def test_empty_long_and_repeated_messages(self):
        status, err = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "   "})
        self.assertEqual((status, err["code"]), (422, "validation_error"))
        status, err = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "x" * 1001})
        self.assertEqual((status, err["code"]), (422, "validation_error"))
        self.assertEqual(self.Thread().search_count([("user_id", "=", self.alice.id)]), 0)  # no chat without a first message
        status, ok = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "x" * 1000})
        self.assertEqual(status, 201)
        tid = ok["thread"]["id"]
        # the same client id twice is one message
        for _i in range(2):
            status, sent = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "once", "clientId": "abc-1"})
            self.assertEqual(status, 201)
        self.assertEqual(self.env["leaders.chat.message"].search_count([("thread_id", "=", int(tid)), ("body", "=", "once")]), 1)

    def test_twenty_messages_a_minute(self):
        _s, ok = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "1"})
        tid = ok["thread"]["id"]
        for n in range(19):
            status, _b = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "m%s" % n})
            self.assertEqual(status, 201, n)
        status, err = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "one too many"})
        self.assertEqual((status, err["code"]), (429, "rate_limited"))

    # ------------------------------------------------------------------ who answers
    def test_who_answers_a_question_about_a_product(self):
        cases = ((self.p_sub, "vendor", "Subco Store"), (self.p_free, "vendor", "Freeco Store"),
                 (self.p_comm, "admin", self.env.company.name), (self.rent, "admin", self.env.company.name),
                 (self.p_plat, "admin", self.env.company.name))
        for tmpl, who, name in cases:
            status, body = self.call("GET", "/chat/product-contact?productId=%s" % tmpl.id, self.alice)
            self.assertEqual(status, 200, body)
            self.assertEqual((body["answeredBy"], body["counterpart"]["name"], body["canContact"]), (who, name, True), tmpl.name)
            self.assertEqual(body["buttonKey"], "chat.btn.vendor" if who == "vendor" else "chat.btn.admin")
        # a visitor sees the button and is asked to sign in
        status, body = self.call("GET", "/chat/product-contact?productId=%s" % self.p_sub.id)
        self.assertEqual((status, body["requiresLogin"], body["canContact"]), (200, True, True))
        status, err = self.call("POST", "/chat/threads", None, {"kind": "product", "productId": str(self.p_sub.id), "text": "hi"})
        self.assertEqual((status, err["code"]), (401, "session_expired"))

    def test_the_vendor_has_no_button_on_their_own_product(self):
        status, body = self.call("GET", "/chat/product-contact?productId=%s" % self.p_sub.id, self.owner_sub)
        self.assertEqual((body["canContact"], body["reason"]), (False, "ownProduct"))
        status, err = self.ask(self.owner_sub, self.p_sub)
        self.assertEqual((status, err["code"]), (403, "own_product"))
        status, err = self.ask(self.staff_sub, self.p_sub)
        self.assertEqual(status, 403)
        # but a vendor asks another vendor like any buyer
        status, ok = self.ask(self.owner_sub, self.p_free)
        self.assertEqual(status, 201, ok)

    def test_a_commission_question_goes_to_the_management_alone(self):
        status, body = self.ask(self.alice, self.p_comm, "Do you have it in blue?")
        self.assertEqual(status, 201, body)
        text = json.dumps(body)
        self.assertNotIn("Commco", text)
        self.assertEqual(body["thread"]["counterpart"], {"type": "platform", "name": self.env.company.name})
        self.assertNotIn("status", body["thread"])  # a product chat has no status
        self.assertNotIn("autoReply", body)  # and no automatic reply
        thread = self.Thread().browse(int(body["thread"]["id"]))
        self.assertEqual((thread.answered_by, thread.seller_type, thread.vendor_id, thread.state),
                         ("admin", "commission", self.v_comm, False))
        # the vendor never meets it
        self.assertEqual(self.Thread().search(self.Thread()._leaders_visible_domain(self.owner_comm, "vendor")).ids, [])
        status, _b = self.call("GET", "/chat/threads/%s" % thread.id, self.owner_comm)
        self.assertEqual(status, 404)
        self.authenticate(self.owner_comm.login, PASSWORD)
        self.assertEqual(self.url_open("/my/vendor/messages/%s" % thread.id).status_code, 404)
        page = self.url_open("/my/vendor/messages")
        self.assertEqual(page.status_code, 200)
        self.assertNotIn("Do you have it in blue", page.text)
        self.assertEqual(self.env["leaders.inbox.entry"].search_count([("user_id", "=", self.owner_comm.id), ("event", "like", "chat_%")]), 0)
        self.assertEqual(self.env["leaders.chat.notify"]._recipients(thread, "owner"), ("admin", self.env["res.users"]))
        # the management sees the true vendor and the kind, and answers
        self.assertEqual((thread.seller_name, thread.owner_name), ("Commco Store", "Alice"))
        self.agent_reply(thread, "Yes, blue is in stock.")
        _s, view = self.call("GET", "/chat/threads/%s" % thread.id, self.alice)
        self.assertEqual([m["text"] for m in view["messages"]], ["Do you have it in blue?", "Yes, blue is in stock."])
        self.assertNotIn("Commco", json.dumps(view))
        # a second question about the same machine joins the chat
        status, again = self.ask(self.alice, self.p_comm, "And in red?")
        self.assertEqual((status, again["thread"]["id"]), (200, body["thread"]["id"]))

    def test_a_rented_machine_goes_to_the_management_even_for_a_subscription_vendor(self):
        _s, sale = self.ask(self.alice, self.p_sub, "Warranty?")
        _s, rent = self.ask(self.alice, self.rent, "Delivery date?")
        a, b = self.Thread().browse(int(sale["thread"]["id"])), self.Thread().browse(int(rent["thread"]["id"]))
        self.assertEqual((a.answered_by, a.seller_type), ("vendor", "subscription"))
        self.assertEqual((b.answered_by, b.seller_type), ("admin", "rental"))
        self.assertNotIn("Subco", json.dumps(rent))
        vendor_sees = self.Thread().search(self.Thread()._leaders_visible_domain(self.owner_sub, "vendor"))
        self.assertEqual(vendor_sees, a)

    def test_the_free_period_vendor_answers_like_a_subscription_vendor(self):
        _s, body = self.ask(self.alice, self.p_free, "Hello")
        self.assertEqual((body["thread"]["counterpart"]["name"], self.Thread().browse(int(body["thread"]["id"])).seller_type),
                         ("Freeco Store", "free"))

    def test_one_chat_per_buyer_product_and_seller(self):
        _s, first = self.ask(self.alice, self.p_sub, "one")
        status, second = self.ask(self.alice, self.p_sub, "two")
        self.assertEqual((status, second["thread"]["id"]), (200, first["thread"]["id"]))
        _s, other = self.ask(self.alice, self.p_free, "three")
        self.assertNotEqual(other["thread"]["id"], first["thread"]["id"])
        _s, bobs = self.ask(self.bob, self.p_sub, "four")
        self.assertNotEqual(bobs["thread"]["id"], first["thread"]["id"])
        # nothing is created when the window is closed without sending
        self.assertEqual(self.Thread().search_count([("user_id", "=", self.alice.id), ("kind", "=", "product")]), 2)

    def test_the_first_message_from_two_devices_makes_one_chat(self):
        Thread = self.Thread()
        prepared = Thread._leaders_prepare("hello", [])
        a, _m = Thread._leaders_start_product(self.alice, self.p_sub, self.v_sub, prepared)
        b, _m = Thread._leaders_start_product(self.alice, self.p_sub, self.v_sub, prepared)
        self.assertEqual(a, b)
        self.assertEqual(len(a.chat_message_ids), 2)

    # ------------------------------------------------------------------ privacy
    def test_nobody_else_reads_a_chat(self):
        _s, body = self.ask(self.alice, self.p_sub, "private")
        tid = body["thread"]["id"]
        for user in (self.bob, self.owner_comm):
            self.assertEqual(self.call("GET", "/chat/threads/%s" % tid, user)[0], 404)
            self.assertEqual(self.call("POST", "/chat/threads/%s/messages" % tid, user, {"text": "hi"})[0], 404)
        # the seller's own vendor account does not read it on the website either: it is answered in the portal
        self.assertEqual(self.call("GET", "/chat/threads/%s" % tid, self.owner_sub)[0], 404)
        self.assertEqual(self.call("GET", "/chat/threads/99999999", self.alice)[0], 404)
        self.assertEqual(self.call("GET", "/chat/threads/abc", self.alice)[0], 404)
        for user in (self.bob, self.owner_comm):
            _s, listing = self.call("GET", "/chat/threads?kind=product", user)
            self.assertEqual(listing["totalCount"], 0)

    def test_the_vendor_sees_the_buyer_name_only(self):
        _s, body = self.ask(self.alice, self.p_sub, "Question")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        view = thread._leaders_view("vendor", self.owner_sub, False)
        self.assertEqual(view["buyer"], "Alice")
        text = json.dumps(view) + json.dumps([m._leaders_view("vendor", self.owner_sub, False) for m in thread.chat_message_ids])
        for secret in ("buyer.example", "+201005550199", str(self.alice.id) + "@"):
            self.assertNotIn(secret, text)
        self.authenticate(self.owner_sub.login, PASSWORD)
        page = self.url_open("/my/vendor/messages/%s" % thread.id)
        self.assertEqual(page.status_code, 200)
        for secret in ("buyer.example", "+201005550199"):
            self.assertNotIn(secret, page.text)
        self.assertIn("Alice", page.text)
        self.assertIn("Sparkfu management can view this chat", page.text)

    # ------------------------------------------------------------------ the vendor portal
    def test_the_vendor_answers_from_the_portal(self):
        _s, body = self.ask(self.alice, self.p_sub, "Does it fit a 150 kVA set?")
        tid = int(body["thread"]["id"])
        self.authenticate(self.owner_sub.login, PASSWORD)
        page = self.url_open("/my/vendor/messages")
        self.assertEqual(page.status_code, 200)
        for text in ("Part Sub 001", "Alice", "Does it fit a 150 kVA set?"):
            self.assertIn(text, page.text)
        self.assertNotIn("/my/vendor/messages/new?buyer", page.text)  # no button to start a chat with a buyer
        for flt, expected in (("unread", True), ("read", False)):
            listing = self.url_open("/my/vendor/messages?filter=%s" % flt)
            self.assertEqual("Part Sub 001" in listing.text, expected, flt)
        conversation = self.url_open("/my/vendor/messages/%s" % tid)
        self.assertEqual(conversation.status_code, 200)
        self.assertIn("lm_chat_form", conversation.text)
        csrf = re.search(r'data-csrf="([^"]+)"', conversation.text).group(1)
        r = self.url_open("/my/vendor/messages/%s/send" % tid, data={"csrf_token": csrf, "text": "Yes, it fits.", "client_uid": "v-1"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["message"]["mine"], True)
        # the buyer sees it in the same chat, on the website, and the vendor's chat is now read
        _s, view = self.call("GET", "/chat/threads/%s" % tid, self.alice)
        self.assertEqual([(m["mine"], m["text"]) for m in view["messages"]], [(True, "Does it fit a 150 kVA set?"), (False, "Yes, it fits.")])
        self.assertEqual(view["messages"][1]["senderName"], "Subco Store")
        self.assertTrue(view["thread"]["monitored"])
        self.assertEqual(self.url_open("/my/vendor/messages?filter=unread").text.count("Part Sub 001"), 0)
        poll = self.url_open("/my/vendor/messages/%s/poll?after=0" % tid).json()
        self.assertEqual(len(poll["messages"]), 2)
        # the management reads along and cannot write
        thread = self.Thread().browse(tid)
        with self.assertRaises(ChatError):
            self.agent_reply(thread)
        self.assertFalse(thread.can_reply)

    def test_the_vendor_portal_keeps_the_roles_apart(self):
        # the vendor asks another vendor as a buyer, and a buyer asks the vendor
        _s, mine = self.ask(self.owner_sub, self.p_free, "My question as a buyer")
        _s, theirs = self.ask(self.alice, self.p_sub, "Their question to me")
        _s, admin = self.call("POST", "/chat/threads", self.owner_sub, {"kind": "admin", "text": "To the management"})
        website = {i["id"] for kind in ("admin", "product") for i in self.call("GET", "/chat/threads?kind=%s" % kind, self.owner_sub)[1]["items"]}
        self.assertEqual(website, {mine["thread"]["id"], admin["thread"]["id"]})
        self.authenticate(self.owner_sub.login, PASSWORD)
        page = self.url_open("/my/vendor/messages").text
        self.assertIn("Their question to me", page)
        self.assertNotIn("My question as a buyer", page)
        self.assertIn('id="lm_chat_%s"' % admin["thread"]["id"], page)
        self.assertNotIn('id="lm_chat_%s"' % mine["thread"]["id"], page)
        self.assertEqual(self.url_open("/my/vendor/messages/%s" % mine["thread"]["id"]).status_code, 404)

    def test_the_vendors_chats_with_the_management_are_the_same_everywhere(self):
        _s, started = self.call("POST", "/chat/threads", self.owner_sub, {"kind": "admin", "text": "Question from the owner"})
        tid = started["thread"]["id"]
        thread = self.Thread().browse(int(tid))
        self.assertEqual((thread.vendor_id, thread.owner_type), (self.v_sub, "vendor"))
        # the staff of the same vendor see and write in it; another vendor does not
        _s, seen = self.call("GET", "/chat/threads/%s" % tid, self.staff_sub)
        self.assertEqual([m["text"] for m in seen["messages"] if not m["auto"]], ["Question from the owner"])
        self.assertEqual(self.call("GET", "/chat/threads/%s" % tid, self.owner_comm)[0], 404)
        thread.write({"owner_seen": False})  # the staff left the chat
        self.agent_reply(thread, "Answer from the management")
        _s, summary = self.call("GET", "/chat/summary", self.owner_sub)
        self.assertEqual(summary["adminUnreadCount"], 1)
        # read in the portal: read on the website too
        self.authenticate(self.owner_sub.login, PASSWORD)
        page = self.url_open("/my/vendor/messages/%s" % tid)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Answer from the management", page.text)
        self.assertIn("Sparkfu Support", page.text)
        _s, summary = self.call("GET", "/chat/summary", self.staff_sub)
        self.assertEqual(summary["adminUnreadCount"], 0)
        # and written in the portal, shown on the website
        csrf = re.search(r'data-csrf="([^"]+)"', page.text).group(1)
        r = self.url_open("/my/vendor/messages/%s/send" % tid, data={"csrf_token": csrf, "text": "Thanks"})
        self.assertEqual(r.status_code, 201, r.text)
        _s, seen = self.call("GET", "/chat/threads/%s" % tid, self.owner_sub)
        self.assertEqual(seen["messages"][-1]["text"], "Thanks")

    def test_a_vendor_starts_a_chat_with_the_management_in_the_portal(self):
        self.authenticate(self.owner_sub.login, PASSWORD)
        form = self.url_open("/my/vendor/messages/new")
        self.assertEqual(form.status_code, 200)
        csrf = re.search(r'name="csrf_token"\s+value="([^"]+)"', form.text).group(1)
        r = self.url_open("/my/vendor/messages/new", data={"csrf_token": csrf, "text": ""})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.Thread().search_count([("vendor_id", "=", self.v_sub.id)]), 0)
        r = self.opener.post(self.base_url() + "/my/vendor/messages/new", data={"csrf_token": csrf, "text": "Hello team"},
                             files={"files": ("plan.pdf", PDF, "application/pdf")}, allow_redirects=False)
        self.assertEqual(r.status_code, 303, r.text[:200])
        thread = self.Thread().search([("vendor_id", "=", self.v_sub.id)])
        self.assertEqual((thread.kind, thread.state, len(thread.chat_message_ids.filtered(lambda m: m.attachment_ids))), ("admin", "new", 1))

    # ------------------------------------------------------------------ lists
    def test_lists_unread_counts_filters_and_order(self):
        _s, a = self.ask(self.alice, self.p_sub, "about sub")
        _s, b = self.ask(self.alice, self.p_free, "about free")
        _s, c = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "to the management"})
        ta, tb = self.Thread().browse(int(a["thread"]["id"])), self.Thread().browse(int(b["thread"]["id"]))
        ta._leaders_post("vendor", self.owner_sub, "answer 1")
        ta._leaders_post("vendor", self.owner_sub, "answer 2")
        _s, listing = self.call("GET", "/chat/threads?kind=product", self.alice)
        self.assertEqual([i["id"] for i in listing["items"]], [a["thread"]["id"], b["thread"]["id"]])  # the newest first
        self.assertEqual([i["unreadCount"] for i in listing["items"]], [2, 0])
        self.assertEqual(listing["items"][0]["lastMessage"]["text"], "answer 2")
        self.assertEqual(listing["unreadCount"], 2)
        _s, unread = self.call("GET", "/chat/threads?kind=product&filter=unread", self.alice)
        self.assertEqual([i["id"] for i in unread["items"]], [a["thread"]["id"]])
        _s, read = self.call("GET", "/chat/threads?kind=product&filter=read", self.alice)
        self.assertEqual([i["id"] for i in read["items"]], [b["thread"]["id"]])
        _s, summary = self.call("GET", "/chat/summary", self.alice)
        self.assertEqual((summary["unreadCount"], summary["productUnreadCount"], summary["adminUnreadCount"]), (2, 2, 0))
        # an old chat that gets a message goes to the top
        tb._leaders_post("vendor", self.owner_free, "hello")
        _s, listing = self.call("GET", "/chat/threads?kind=product", self.alice)
        self.assertEqual(listing["items"][0]["id"], b["thread"]["id"])
        # opening it reads it
        self.call("GET", "/chat/threads/%s" % a["thread"]["id"], self.alice)
        _s, summary = self.call("GET", "/chat/summary", self.alice)
        self.assertEqual(summary["productUnreadCount"], 1)
        status, err = self.call("GET", "/chat/threads?kind=other", self.alice)
        self.assertEqual((status, err["code"]), (422, "validation_error"))
        # the management chats are in their own list, with a status
        _s, admins = self.call("GET", "/chat/threads?kind=admin", self.alice)
        self.assertEqual([(i["id"], i["status"]) for i in admins["items"]], [(c["thread"]["id"], "new")])
        for item in listing["items"]:
            self.assertNotIn("status", item)

    def test_polling_gets_only_what_is_new(self):
        _s, a = self.ask(self.alice, self.p_sub, "first")
        tid = a["thread"]["id"]
        _s, first = self.call("GET", "/chat/threads/%s" % tid, self.alice)
        last = first["messages"][-1]["id"]
        self.assertEqual(self.call("GET", "/chat/threads/%s?after=%s" % (tid, last), self.alice)[1]["messages"], [])
        self.Thread().browse(int(tid))._leaders_post("vendor", self.owner_sub, "second")
        _s, news = self.call("GET", "/chat/threads/%s?after=%s" % (tid, last), self.alice)
        self.assertEqual([m["text"] for m in news["messages"]], ["second"])
        # paging backwards
        _s, page = self.call("GET", "/chat/threads/%s?limit=1" % tid, self.alice)
        self.assertEqual(([m["text"] for m in page["messages"]], page["hasMore"]), (["second"], True))
        _s, older = self.call("GET", "/chat/threads/%s?limit=1&before=%s" % (tid, page["messages"][0]["id"]), self.alice)
        self.assertEqual(([m["text"] for m in older["messages"]], older["hasMore"]), (["first"], False))

    # ------------------------------------------------------------------ files
    def test_files_are_for_the_two_sides_and_the_management_only(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, data={"kind": "admin", "text": "see attached"},
                             files=[("files", ("p.png", PNG, "image/png")), ("files", ("d.pdf", PDF, "application/pdf"))])
        self.assertEqual(_s, 201, body)
        files = body["message"]["files"]
        self.assertEqual([(f["name"], f["isImage"]) for f in files], [("p.png", True), ("d.pdf", False)])
        r = self.opener.get(self.base_url() + files[0]["url"], headers={"Authorization": "Bearer %s" % self.token(self.alice)})
        self.assertEqual((r.status_code, r.content[:4], r.headers["X-Content-Type-Options"]), (200, PNG[:4], "nosniff"))
        pdf = self.opener.get(self.base_url() + files[1]["url"], headers={"Authorization": "Bearer %s" % self.token(self.alice)})
        self.assertIn("attachment", pdf.headers["Content-Disposition"])
        self.assertEqual(self.call("GET", files[0]["url"], self.bob)[0], 404)  # a stranger
        self.assertEqual(self.call("GET", files[0]["url"])[0], 401)  # nobody signed in
        # the management opens it from the back office
        self.authenticate("admin", "admin")
        self.assertEqual(self.url_open("/leaders/chat/file/%s" % files[0]["id"]).status_code, 200)
        self.authenticate(self.bob.login, PASSWORD)
        self.assertEqual(self.url_open("/leaders/chat/file/%s" % files[0]["id"]).status_code, 404)
        attachment = self.env["ir.attachment"].browse(int(files[0]["id"]))
        self.assertFalse(attachment.public)

    def test_odd_ids_and_client_ids_are_handled(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "hi", "clientId": 'x"]'})
        self.assertEqual(_s, 201, body)
        self.assertEqual(body["message"]["clientId"], None)  # a client id with odd characters is not kept
        tid = body["thread"]["id"]
        for bad in ("2\u00b2", "9" * 30):
            self.assertEqual(self.call("GET", "/chat/threads/%s" % bad, self.alice)[0], 404)
        _s, one = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "a", "clientId": "same-1"})
        self.assertEqual(one["message"]["clientId"], "same-1")
        # the other side using the same id does not get the first message back
        thread = self.Thread().browse(int(tid))
        mine = thread.chat_message_ids.filtered(lambda m: m.client_uid == "same-1")
        other = thread._leaders_post("admin", self.agent, "from the desk", client_uid="same-1")
        self.assertNotEqual(other, mine)
        self.assertEqual(other.body, "from the desk")

    def test_a_file_alone_is_a_message_and_bad_files_are_refused(self):
        status, ok = self.call("POST", "/chat/threads", self.alice, data={"kind": "admin"}, files=[("files", ("p.jpg", JPG, "image/jpeg"))])
        self.assertEqual((status, ok["message"]["text"]), (201, ""))
        tid = ok["thread"]["id"]
        before = self.env["leaders.chat.message"].search_count([("thread_id", "=", int(tid))])
        for name, data, code in (("v.exe", b"MZ" + b"0" * 50, "file_type"), ("fake.png", PDF, "file_type"),
                                 ("huge.pdf", PDF + b"0" * chat_tools.MAX_FILE_BYTES, "file_too_big")):
            status, err = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, data={"text": "x"},
                                    files=[("files", (name, data, "application/octet-stream"))])
            self.assertEqual((status, err["code"]), (422, code), name)
        status, err = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, data={"text": "x"},
                                files=[("files", ("%s.png" % n, PNG, "image/png")) for n in range(6)])
        self.assertEqual(status, 422)
        self.assertEqual(self.env["leaders.chat.message"].search_count([("thread_id", "=", int(tid))]), before)  # nothing kept

    def test_the_management_sends_a_file(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "hello"})
        thread = self.Thread().browse(int(body["thread"]["id"]))
        self.agent_reply(thread, "Here is the form", [("form.pdf", PDF)])
        _s, view = self.call("GET", "/chat/threads/%s" % thread.id, self.alice)
        self.assertEqual([f["name"] for f in view["messages"][-1]["files"]], ["form.pdf"])

    def test_a_virus_is_refused(self):
        original = chat_tools.scanner
        chat_tools.scanner = lambda: ["/bin/false"]
        try:
            status, err = self.call("POST", "/chat/threads", self.alice, data={"kind": "admin", "text": "x"},
                                    files=[("files", ("p.png", PNG, "image/png"))])
        finally:
            chat_tools.scanner = original
        self.assertEqual((status, err["code"]), (422, "file_infected"))
        self.assertEqual(self.Thread().search_count([("user_id", "=", self.alice.id)]), 0)

    # ------------------------------------------------------------------ read only
    def test_a_product_that_goes_away_leaves_the_chat_read_only(self):
        _s, body = self.ask(self.alice, self.p_sub, "Still there?")
        tid = body["thread"]["id"]
        self.p_sub.is_published = False
        _s, view = self.call("GET", "/chat/threads/%s" % tid, self.alice)
        self.assertEqual((view["thread"]["readOnly"], view["thread"]["readOnlyReason"], view["messages"][0]["text"]),
                         (True, "productUnavailable", "Still there?"))
        status, err = self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "hello?"})
        self.assertEqual((status, err["code"], err["reason"]), (409, "chat_read_only", "product_unavailable"))
        self.assertEqual(self.ask(self.bob, self.p_sub)[0], 404)  # nobody can ask about it now
        self.p_sub.is_published = True
        self.assertEqual(self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "back"})[0], 201)  # the same chat goes on
        self.v_sub.vendor_state = "frozen"
        self.assertEqual(self.call("POST", "/chat/threads/%s/messages" % tid, self.alice, {"text": "x"})[0], 409)
        self.v_sub.vendor_state = "approved"

    def test_a_vendor_who_turns_to_commission_closes_the_old_chats(self):
        vendor = self.env["res.partner"].create({"name": "Switchco", "vendor_store_name": "Switchco Store",
                                                 "is_marketplace_vendor": True, "vendor_state": "approved",
                                                 "leaders_contract_model": "subscription"})
        tmpl = self.p_sub.copy({"name": "Part Switch 009", "leaders_part_number": "SW9", "marketplace_owner_vendor_id": vendor.id,
                                "marketplace_state": "published", "is_published": True})
        self.env.flush_all()
        _s, old = self.ask(self.alice, tmpl, "before the change")
        self.assertEqual(self.Thread().browse(int(old["thread"]["id"])).answered_by, "vendor")
        vendor.leaders_contract_model = "commission"
        _s, contact = self.call("GET", "/chat/product-contact?productId=%s" % tmpl.id, self.alice)
        self.assertEqual((contact["answeredBy"], contact["counterpart"]["name"]), ("admin", self.env.company.name))
        self.assertNotIn("threadId", contact)  # the old chat is put away: the button opens a new one
        status, err = self.call("POST", "/chat/threads/%s/messages" % old["thread"]["id"], self.alice, {"text": "x"})
        self.assertEqual((status, err["reason"]), (409, "superseded"))
        status, new = self.ask(self.alice, tmpl, "after the change")
        self.assertEqual(status, 201)
        self.assertNotEqual(new["thread"]["id"], old["thread"]["id"])
        self.assertEqual(self.Thread().browse(int(new["thread"]["id"])).answered_by, "admin")
        self.assertTrue(self.Thread().browse(int(old["thread"]["id"])).superseded)
        # the old chat can still be read
        _s, view = self.call("GET", "/chat/threads/%s" % old["thread"]["id"], self.alice)
        self.assertEqual(view["messages"][0]["text"], "before the change")

    # ------------------------------------------------------------------ the management asks the vendor
    def test_the_management_asks_the_vendor_without_the_buyer(self):
        _s, body = self.ask(self.alice, self.p_comm, "What oil does it take?")
        product_chat = self.Thread().browse(int(body["thread"]["id"]))
        ask = product_chat._leaders_ask_vendor(self.agent, "What oil does this part take?")
        self.assertEqual((ask.kind, ask.state, ask.vendor_id, ask.product_tmpl_id, ask.source_thread_id),
                         ("admin", "in_progress", self.v_comm, self.p_comm, product_chat))
        self.assertEqual(ask.chat_message_ids.mapped("auto"), [False])  # no automatic reply
        text = json.dumps([m._leaders_view("owner", self.owner_comm, False) for m in ask.chat_message_ids]) + \
            json.dumps(ask._leaders_view("owner", self.owner_comm, False))
        self.assertNotIn("Alice", text)
        self.assertNotIn("What oil does it take", text)
        _s, theirs = self.call("GET", "/chat/threads?kind=admin", self.owner_comm)
        self.assertEqual([i["id"] for i in theirs["items"]], [str(ask.id)])
        self.assertEqual(theirs["items"][0]["product"]["name"], "Part Comm 002")
        self.assertEqual(theirs["items"][0]["unreadCount"], 1)
        entry = self.env["leaders.inbox.entry"].search([("user_id", "=", self.owner_comm.id), ("event", "=", "chat_message")])
        self.assertEqual(len(entry), 1)
        # a chat answered by the vendor itself cannot be asked about
        _s, other = self.ask(self.alice, self.p_sub, "x")
        from odoo.exceptions import UserError
        with self.assertRaises(UserError):
            self.Thread().browse(int(other["thread"]["id"]))._leaders_ask_vendor(self.agent, "no")
        with self.assertRaises(UserError):
            product_chat._leaders_ask_vendor(self.viewer, "no")

    # ------------------------------------------------------------------ notifications
    def test_one_notification_for_all_the_unread_messages_of_a_chat(self):
        _s, body = self.ask(self.alice, self.p_sub, "hello")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        Entry = self.env["leaders.inbox.entry"]
        entries = Entry.search([("user_id", "=", self.owner_sub.id), ("event", "=", "chat_message")])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries.title, "New message from Alice")
        self.assertEqual((entries.res_model, entries.res_id), ("leaders.chat.thread", thread.id))
        for n in range(4):
            self.ask(self.alice, self.p_sub, "more %s" % n)
        entries = Entry.search([("user_id", "=", self.owner_sub.id), ("event", "=", "chat_message")])
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries.body, "5 new messages")
        # staff of the same vendor are told too
        self.assertEqual(Entry.search_count([("user_id", "=", self.staff_sub.id), ("event", "=", "chat_message")]), 1)
        # the answer reaches the buyer once, with the vendor's name
        thread._leaders_post("vendor", self.owner_sub, "an answer")
        mine = Entry.search([("user_id", "=", self.alice.id), ("event", "=", "chat_message")])
        self.assertEqual((len(mine), mine.title), (1, "New message from Subco Store"))
        # no email, no sms: only the list and the push
        self.assertEqual(self.env["mail.mail"].search_count([("email_to", "like", "buyer.example")]), 0)

    def test_opening_the_chat_reads_its_entry_in_the_bell_so_the_next_message_is_told(self):
        _s, body = self.ask(self.alice, self.p_sub, "hello")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        Entry = self.env["leaders.inbox.entry"]
        thread._leaders_post("vendor", self.owner_sub, "first answer")
        mine = Entry.search([("user_id", "=", self.alice.id), ("event", "=", "chat_message")])
        self.assertEqual((len(mine), mine.read), (1, False))
        # the entry tells which chat it opens
        _s, inbox = self.call("GET", "/account/inbox", self.alice)
        self.assertEqual(inbox["items"][0]["threadId"], str(thread.id))
        self.assertEqual(inbox["items"][0]["kind"], "product")
        self.assertNotIn("portalUrl", inbox["items"][0])  # a buyer opens it in the app
        vendor_entry = self.env["leaders.inbox.entry"].search([("user_id", "=", self.owner_sub.id), ("event", "=", "chat_message")])
        _s, vendor_inbox = self.call("GET", "/account/inbox", self.owner_sub)
        self.assertEqual(vendor_inbox["items"][0]["portalUrl"].rsplit("/", 2)[-2:], ["messages", str(thread.id)])
        # the buyer opens the chat: the entry is read, and the vendor's staff entries too when the vendor opens theirs
        self.call("GET", "/chat/threads/%s" % thread.id, self.alice)
        self.assertTrue(mine.read)
        thread.owner_seen = False  # the buyer has gone away from the screen
        thread._leaders_post("vendor", self.owner_sub, "second answer")
        fresh = Entry.search([("user_id", "=", self.alice.id), ("event", "=", "chat_message"), ("read", "=", False)])
        self.assertEqual((len(fresh), fresh.title), (1, "New message from Subco Store"))  # told again
        vendor_entries = Entry.search([("user_id", "in", (self.owner_sub | self.staff_sub).ids), ("event", "=", "chat_message")])
        self.assertTrue(vendor_entries and not any(vendor_entries.mapped("read")))
        thread._leaders_mark_read("vendor")  # one of the vendor's people opens it: it is read for all of them
        self.assertTrue(all(vendor_entries.mapped("read")))

    def test_the_first_message_sent_again_is_the_same_chat(self):
        first = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "I need help", "clientId": "first-1"})
        again = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "I need help", "clientId": "first-1"})
        self.assertEqual((first[0], again[0]), (201, 200))
        self.assertEqual(first[1]["thread"]["id"], again[1]["thread"]["id"])
        self.assertEqual(first[1]["message"]["id"], again[1]["message"]["id"])
        self.assertEqual(self.Thread().search_count([("kind", "=", "admin"), ("user_id", "=", self.alice.id)]), 1)
        # another id is another chat, and so is the same id from another person
        other = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "second subject", "clientId": "first-2"})
        self.assertNotEqual(other[1]["thread"]["id"], first[1]["thread"]["id"])
        bob = self.call("POST", "/chat/threads", self.bob, {"kind": "admin", "text": "mine", "clientId": "first-1"})
        self.assertNotEqual(bob[1]["thread"]["id"], first[1]["thread"]["id"])

    def test_nothing_is_sent_to_a_person_who_has_the_chat_open(self):
        _s, body = self.ask(self.alice, self.p_sub, "hello")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        self.call("GET", "/chat/threads/%s" % thread.id, self.alice)  # the buyer has it open
        Entry = self.env["leaders.inbox.entry"]
        before = Entry.search_count([("user_id", "=", self.alice.id)])
        thread._leaders_post("vendor", self.owner_sub, "seen at once")
        self.assertEqual(Entry.search_count([("user_id", "=", self.alice.id)]), before)
        _s, summary = self.call("GET", "/chat/summary", self.alice)
        self.assertEqual(summary["unreadCount"], 0)

    def test_the_user_is_told_when_the_status_changes(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "help"})
        thread = self.Thread().browse(int(body["thread"]["id"]))
        thread._leaders_set_state("resolved", self.agent)
        entry = self.env["leaders.inbox.entry"].search([("user_id", "=", self.alice.id), ("event", "=", "chat_status")])
        self.assertEqual(entry.title, "Your chat status is now: Resolved")
        thread._leaders_set_state("in_progress", self.agent)  # no notice for a move back
        self.assertEqual(self.env["leaders.inbox.entry"].search_count([("user_id", "=", self.alice.id), ("event", "=", "chat_status")]), 1)

    # ------------------------------------------------------------------ the email after 24 hours
    def _age(self, thread, hours):
        stamp = fields.Datetime.now() - timedelta(hours=hours)
        thread.sudo().write({"awaiting_since": stamp})
        self.env.cr.execute("UPDATE leaders_chat_message SET create_date = %s WHERE thread_id = %s", (stamp, thread.id))
        self.env["leaders.chat.message"].invalidate_model()

    def test_the_vendor_gets_one_email_with_the_messages_after_a_day(self):
        _s, body = self.ask(self.alice, self.p_sub, "first question")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        self.ask(self.alice, self.p_sub, "second question")
        self.ask(self.alice, self.p_sub, "third question")
        Notify, Mail = self.env["leaders.chat.notify"], self.env["mail.mail"]
        Mail.search([]).unlink()
        Notify._cron_no_reply()
        self.assertEqual(Mail.search_count([]), 0)  # not yet
        self._age(thread, 25)
        self.assertTrue(thread.no_reply)
        self.assertEqual(self.Thread().search([("no_reply", "=", True)]), thread)
        Notify._cron_no_reply()
        mails = Mail.search([])
        self.assertEqual(sorted(email_normalize(m.email_to) for m in mails), sorted([self.owner_sub.email, self.staff_sub.email]))
        mail = mails[0]
        for text in ("first question", "second question", "third question", "Alice", "Part Sub 001", "/my/vendor/messages/%s" % thread.id):
            self.assertIn(text, mail.body_html)
        for secret in ("buyer.example", "+201005550199"):
            self.assertNotIn(secret, mail.body_html + mail.subject)
        self.assertEqual(mail.subject, "A message has been waiting for your reply for 24 hours")
        Notify._cron_no_reply()  # never again for the same batch
        self.assertEqual(Mail.search_count([]), 2)
        # an answer, then a new question: a new email after another day
        thread._leaders_post("vendor", self.owner_sub, "answer")
        self.assertFalse(thread.no_reply)
        self.ask(self.alice, self.p_sub, "fourth question")
        self._age(thread, 30)
        Notify._cron_no_reply()
        self.assertEqual(Mail.search_count([]), 4)

    def test_an_answer_in_time_stops_the_email(self):
        _s, body = self.ask(self.alice, self.p_sub, "quick")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        thread._leaders_post("vendor", self.owner_sub, "done")
        self._age(thread, 30)
        thread.sudo().awaiting_since = False
        self.env["mail.mail"].search([]).unlink()
        self.env["leaders.chat.notify"]._cron_no_reply()
        self.assertEqual(self.env["mail.mail"].search_count([]), 0)

    def test_a_vendor_who_only_read_still_gets_the_email(self):
        _s, body = self.ask(self.alice, self.p_sub, "read but not answered")
        thread = self.Thread().browse(int(body["thread"]["id"]))
        thread._leaders_mark_read("vendor")
        self._age(thread, 26)
        self.env["mail.mail"].search([]).unlink()
        self.env["leaders.chat.notify"]._cron_no_reply()
        self.assertEqual(self.env["mail.mail"].search_count([]), 2)

    def test_the_management_gets_the_email_for_its_chats_and_the_vendor_does_not(self):
        self.env["ir.config_parameter"].sudo().set_param("leaders_marketplace.chat_admin_email", "desk@spark.example")
        _s, comm = self.ask(self.alice, self.p_comm, "to the management for the vendor")
        _s, adm = self.call("POST", "/chat/threads", self.bob, {"kind": "admin", "text": "to the management"})
        threads = self.Thread().browse([int(comm["thread"]["id"]), int(adm["thread"]["id"])])
        for thread in threads:
            self._age(thread, 25)
        Mail = self.env["mail.mail"]
        Mail.search([]).unlink()
        self.env["leaders.chat.notify"]._cron_no_reply()
        mails = Mail.search([])
        self.assertEqual(mails.mapped("email_to"), ["desk@spark.example"] * 2)
        self.assertEqual(Mail.search_count([("email_to", "like", "chat.example")]), 0)  # no vendor mail
        self.assertTrue(any("Alice" in m.body_html for m in mails))  # the management knows who it is
        self.assertNotIn("+201005550199", "".join(mails.mapped("body_html")))
        self.assertIn("Part Comm 002", "".join(mails.mapped("body_html")))

    def test_no_email_for_a_resolved_or_closed_chat_or_a_read_only_one(self):
        self.env["ir.config_parameter"].sudo().set_param("leaders_marketplace.chat_admin_email", "desk@spark.example")
        _s, a = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "one"})
        _s, b = self.call("POST", "/chat/threads", self.bob, {"kind": "admin", "text": "two"})
        _s, c = self.ask(self.alice, self.p_sub, "three")
        ta, tb, tc = (self.Thread().browse(int(x["thread"]["id"])) for x in (a, b, c))
        ta._leaders_set_state("resolved", self.agent)
        tb._leaders_set_state("closed", self.agent)
        self.p_sub.is_published = False
        for thread in (ta, tb, tc):
            self._age(thread, 30)
        self.env["mail.mail"].search([]).unlink()
        self.env["leaders.chat.notify"]._cron_no_reply()
        self.assertEqual(self.env["mail.mail"].search_count([]), 0)

    # ------------------------------------------------------------------ the back office
    def test_the_back_office_lists_and_filters(self):
        _s, sub = self.ask(self.alice, self.p_sub, "sub")
        _s, comm = self.ask(self.alice, self.p_comm, "commission")
        _s, rent = self.ask(self.bob, self.rent, "rent")
        _s, free = self.ask(self.bob, self.p_free, "free")
        _s, adm = self.call("POST", "/chat/threads", self.bob, {"kind": "admin", "text": "admin chat"})
        Thread = self.Thread().with_user(self.agent)
        # only the chats of this test, the database may hold others
        mine = [("id", "in", [int(x["thread"]["id"]) for x in (sub, comm, rent, free, adm)])]
        product = mine + [("kind", "=", "product")]
        by_admin = Thread.search(product + [("answered_by", "=", "admin")])
        by_vendor = Thread.search(product + [("answered_by", "=", "vendor")])
        self.assertEqual(sorted(by_admin.mapped("seller_type")), ["commission", "rental"])
        self.assertEqual(sorted(by_vendor.mapped("seller_type")), ["free", "subscription"])
        self.assertEqual(Thread.search_count(product), 4)
        self.assertEqual(Thread.search(mine + [("kind", "=", "admin")]).owner_name, "Bob")
        # what the management has not read: its own chats, never the vendor's
        unread = Thread.search(mine + [("unread_admin", ">", 0)])
        self.assertEqual(sorted(t.seller_type or "" for t in unread), ["", "commission", "rental"])
        # search by vendor, buyer, product
        self.assertEqual(Thread.search(product + [("vendor_id", "=", self.v_comm.id)]).product_tmpl_id, self.p_comm)
        self.assertEqual(sorted(Thread.search(product + [("user_id", "=", self.bob.id)]).mapped("seller_type")), ["free", "rental"])
        self.assertEqual(Thread.search(product + [("product_tmpl_id", "=", self.rent.id)]).seller_type, "rental")
        # opening a chat the management answers reads it; one the vendor answers stays as it is
        comm_thread = self.Thread().browse(int(comm["thread"]["id"]))
        comm_thread.with_user(self.agent).web_read({"state": {}})
        self.assertEqual(comm_thread.unread_admin, 0)
        sub_thread = self.Thread().browse(int(sub["thread"]["id"]))
        sub_thread.with_user(self.agent).web_read({"state": {}})
        self.assertEqual(sub_thread.admin_read_id, 0)
        self.assertEqual(sub_thread.vendor_read_id, 0)  # still unread for the vendor
        self.assertEqual(sub_thread.unread_admin, 0)

    def test_the_viewer_reads_and_the_agent_writes(self):
        _s, comm = self.ask(self.alice, self.p_comm, "question")
        thread = self.Thread().browse(int(comm["thread"]["id"]))
        self.assertEqual(thread.with_user(self.viewer).owner_name, "Alice")
        self.assertFalse(thread.with_user(self.viewer).can_reply)
        with self.assertRaises(ChatError):
            thread._leaders_post("admin", self.viewer, "no")
        self.assertTrue(thread.with_user(self.agent).can_reply)
        # the buyer is not staff
        from odoo.exceptions import AccessError
        with self.assertRaises(AccessError):
            thread.with_user(self.alice).read(["owner_name"])
        # the management answers inside the chat of the back office, there is no box to open
        self.agent.write({"password": PASSWORD})
        self.authenticate(self.agent.login, PASSWORD)
        csrf = re.search(r'csrf_token:\s*"([^"]+)"', self.url_open("/odoo").text).group(1)
        r = self.url_open("/leaders/chat/backend/send", data={"csrf_token": csrf, "thread_id": thread.id, "text": "From the desk",
                                                               "client_uid": "b-1"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(thread.chat_message_ids[-1].body, "From the desk")
        self.assertEqual(thread.chat_message_ids[-1].author_id, self.agent)  # known inside Odoo
        again = self.url_open("/leaders/chat/backend/send", data={"csrf_token": csrf, "thread_id": thread.id, "text": "From the desk",
                                                                   "client_uid": "b-1"})
        self.assertEqual(len(thread.chat_message_ids.filtered(lambda m: m.client_uid == "b-1")), 1)  # sent twice, there once
        self.assertEqual(again.status_code, 201)
        polled = self.make_jsonrpc_request("/leaders/chat/backend/poll", {"thread_id": thread.id, "after": 0})
        self.assertTrue(polled["canWrite"])
        self.assertEqual([m["text"] for m in polled["messages"]][-1], "From the desk")
        self.assertEqual(thread.unread_admin, 0)  # it is open: it is read
        after = polled["messages"][-1]["id"]
        self.assertEqual(self.make_jsonrpc_request("/leaders/chat/backend/poll", {"thread_id": thread.id, "after": int(after)})["messages"], [])
        _s, view = self.call("GET", "/chat/threads/%s" % thread.id, self.alice)
        self.assertEqual(view["messages"][-1]["senderName"], self.env.company.name)  # not the member's name
        self.assertNotIn(self.agent.name, json.dumps(view))
        # a viewer reads in the same place but cannot write
        self.viewer.write({"password": PASSWORD})
        self.authenticate(self.viewer.login, PASSWORD)
        csrf = re.search(r'csrf_token:\s*"([^"]+)"', self.url_open("/odoo").text).group(1)
        polled = self.make_jsonrpc_request("/leaders/chat/backend/poll", {"thread_id": thread.id, "after": 0})
        self.assertFalse(polled["canWrite"])
        denied = self.url_open("/leaders/chat/backend/send", data={"csrf_token": csrf, "thread_id": thread.id, "text": "no"})
        self.assertEqual(denied.status_code, 403)

    def test_the_picture_next_to_a_message(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "my picture"})
        tid = body["thread"]["id"]
        thread = self.Thread().browse(int(tid))
        thread._leaders_post("admin", self.agent, "from the desk")
        _s, view = self.call("GET", "/chat/threads/%s" % tid, self.alice)
        first, auto, desk = view["messages"][0], view["messages"][1], view["messages"][2]
        for message in (first, desk):
            self.assertEqual(message["avatarUrl"], "/chat/avatars/%s" % message["id"])
        # the buyer's own picture; the management is the company to the buyer, never the member of the staff
        r = self.opener.get(self.base_url() + first["avatarUrl"], headers={"Authorization": "Bearer %s" % self.token(self.alice)})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.headers["Content-Type"].startswith("image/"))
        message = self.env["leaders.chat.message"].browse(int(desk["id"]))
        self.assertEqual(message._leaders_avatar_partner("owner"), self.env.company.partner_id)
        self.assertEqual(message._leaders_avatar_partner("admin"), self.agent.partner_id)
        # someone else's chat has no picture to give
        r = self.opener.get(self.base_url() + first["avatarUrl"], headers={"Authorization": "Bearer %s" % self.token(self.bob)})
        self.assertEqual(r.status_code, 404)
        # the vendor of a product answers with the store's picture
        _s, prod = self.ask(self.alice, self.p_sub, "which oil?")
        pthread = self.Thread().browse(int(prod["thread"]["id"]))
        answer = pthread._leaders_post("vendor", self.owner_sub, "this one")
        self.assertEqual(answer._leaders_avatar_partner("owner"), self.v_sub)

    def test_each_kind_of_chat_has_its_own_group(self):
        _s, cust = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "customer"})
        _s, vend = self.call("POST", "/chat/threads", self.owner_sub, {"kind": "admin", "text": "vendor"})
        _s, prod = self.ask(self.alice, self.p_comm, "management product")
        _s, mon = self.ask(self.alice, self.p_sub, "vendor product")
        ids = {k: int(v["thread"]["id"]) for k, v in (("customers", cust), ("vendors", vend), ("product_admin", prod), ("product_vendor", mon))}
        Thread = self.Thread()
        for key, thread_id in ids.items():
            self.assertEqual(Thread.browse(thread_id).chat_type, key)

        def staff(name, *groups):
            return self.env["res.users"].create({
                "name": name, "login": name + "@desk.example",
                "groups_id": [Command.set([self.env.ref("leaders_marketplace." + g).id for g in groups])]})
        only_customers = staff("custs", "group_chat_customers")
        only_products = staff("prods", "group_chat_product_admin", "group_chat_agent")
        nobody = staff("nobody", "group_chat_agent")
        seen = lambda user: sorted(Thread.with_user(user).search([("id", "in", list(ids.values()))]).mapped("chat_type"))
        self.assertEqual(seen(only_customers), ["customers"])
        self.assertEqual(seen(only_products), ["product_admin"])
        from odoo.exceptions import AccessError
        with self.assertRaises(AccessError):
            seen(nobody)  # an agent with no kind of chat reads nothing
        self.assertEqual(seen(self.viewer), sorted(ids))
        self.assertEqual(seen(self.agent), sorted(ids))
        # the same in the way the chats are met: a reader of the customers reads, never writes; the agent writes only what is read
        customer = Thread.browse(ids["customers"])
        self.assertEqual(customer._leaders_party_of(only_customers), "admin")
        self.assertIsNone(customer._leaders_party_of(only_products))
        self.assertIsNone(customer._leaders_party_of(nobody))
        with self.assertRaises(ChatError):
            customer._leaders_post("admin", only_customers, "no")
        with self.assertRaises(ChatError):
            customer._leaders_post("admin", only_products, "no")
        self.assertTrue(Thread.browse(ids["product_admin"])._leaders_post("admin", only_products, "yes"))

    def test_the_staff_hear_a_message_of_their_kind_of_chat(self):
        def staff(name, *groups):
            return self.env["res.users"].create({
                "name": name, "login": name + "@desk.example",
                "groups_id": [Command.set([self.env.ref("leaders_marketplace." + g).id for g in groups])]})
        customers = staff("hear1", "group_chat_customers")
        products = staff("hear2", "group_chat_product_admin")
        Bus = self.env["bus.bus"].sudo()

        def heard(user):
            self.env.cr.precommit.run()  # the bus writes what it has to send when the work is saved
            return Bus.search([("channel", "like", '"res.partner",%s]' % user.partner_id.id)]).filtered(
                lambda b: "leaders_chat/message" in b.message)
        self.env.cr.precommit.run()
        Bus.search([]).unlink()
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "need help"})
        self.assertTrue(heard(customers) and heard(self.viewer) and heard(self.agent))
        self.assertFalse(heard(products))
        self.assertIn("need help", heard(customers)[0].message)
        # a question the vendor answers is not a noise for the management
        self.env.cr.precommit.run()
        Bus.search([]).unlink()
        self.ask(self.alice, self.p_sub, "for the vendor")
        self.assertFalse(heard(customers) or heard(self.viewer) or heard(products))
        self.env.cr.precommit.run()
        Bus.search([]).unlink()
        self.ask(self.alice, self.p_comm, "for the management")
        self.assertTrue(heard(products) and heard(self.viewer))
        self.assertFalse(heard(customers))

    def test_a_sent_message_is_never_changed_or_deleted(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "keep me"})
        message = self.Thread().browse(int(body["thread"]["id"])).chat_message_ids[0]
        from odoo.exceptions import AccessError
        for user in (self.alice, self.agent, self.owner_sub):
            with self.assertRaises(AccessError):
                message.with_user(user).write({"body": "changed"})
            with self.assertRaises(AccessError):
                message.with_user(user).unlink()

    def test_the_settings_text_is_the_automatic_reply(self):
        params = self.env["ir.config_parameter"].sudo()
        params.set_param("leaders_marketplace.chat_auto_reply_en", "We will be in touch")
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "hello"})
        self.assertEqual(body["autoReply"]["text"], "We will be in touch")
        params.set_param("leaders_marketplace.chat_working_hours_en", "Sun-Thu 9-17")
        _s, summary = self.call("GET", "/chat/summary", self.alice)
        self.assertEqual(summary["workingHours"], "Sun-Thu 9-17")

    def test_the_styles_of_the_site_still_compile(self):
        page = self.url_open("/web/login").text
        for css in re.findall(r'href="(/web/assets/[^"]+\.css)"', page):
            self.assertNotIn("css_error_message", self.url_open(css).text, css)

    def test_the_ids_are_texts_and_the_api_is_cors_safe(self):
        _s, body = self.call("POST", "/chat/threads", self.alice, {"kind": "admin", "text": "hello"})
        self.assertIsInstance(body["thread"]["id"], str)
        r = self.opener.request("OPTIONS", self.base_url() + "/chat/threads")
        self.assertEqual(r.status_code, 204)
