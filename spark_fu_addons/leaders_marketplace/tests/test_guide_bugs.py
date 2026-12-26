"""Bugs found while writing the meeting guide: each test failed before its fix."""
from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval

from .test_returns_reserve import ReserveCommon
from .test_security_rpc import PORTAL_PASSWORD, MarketplacePortalUserCommon
from .test_vendor_api import BASE, VendorApiCommon
from .test_vendor_penalty import PenaltyCommon


@tagged("post_install", "-at_install")
class TestKpiAndAccessBugs(MarketplacePortalUserCommon):

    def test_kpi_rates_are_not_multiplied_again(self):
        """The rates are stored as 0..100; the "percentage" widget expects 0..1 and showed 7500% for 75%."""
        arch = self.env["leaders.vendor.kpi"].get_view(view_type="list")["arch"]
        for name in ("completion_rate", "cancellation_rate", "late_shipment_rate"):
            field = etree.fromstring(arch).find(".//field[@name='%s']" % name)
            self.assertIsNotNone(field, name)
            self.assertNotEqual(field.get("widget"), "percentage", name)
            self.assertIn("%", field.get("string"), name)

    def test_contact_messages_are_private(self):
        record = self.env["leaders.contact.request"].create({
            "sender_name": "Someone", "email": "someone@example.com", "subject": "Hello", "message": "Private"})
        for user in (self.owner_user, self.staff_user,
                     self.env.ref("base.public_user")):
            model = self.env(user=user.id)["leaders.contact.request"]
            for operation in ("read", "write", "create", "unlink"):
                with self.assertRaises(AccessError, msg="%s %s" % (user.login, operation)):
                    model.browse(record.id).check_access(operation)


@tagged("post_install", "-at_install")
class TestContractSwitchBugs(MarketplacePortalUserCommon):

    def _switch(self, **vals):
        self.vendor.write({"leaders_contract_model": "commission", "leaders_contract_onboarded": True,
                           "leaders_subscription_until": vals.pop("until", False)})
        return self.env["leaders.contract.switch"].create(dict(
            {"vendor_id": self.vendor.id, "from_model": "commission", "to_model": "subscription"}, **vals))

    def test_approving_a_switch_to_subscription_dates_it(self):
        """Without a date the vendor never lapses and never pays."""
        self.vendor.leaders_free_until = False
        self._switch().action_approve()
        self.assertEqual(self.vendor.leaders_subscription_until, fields.Date.context_today(self.vendor))

    def test_approving_a_switch_keeps_a_paid_period(self):
        paid = fields.Date.add(fields.Date.context_today(self.vendor), days=40)
        self._switch(until=paid).action_approve()
        self.assertEqual(self.vendor.leaders_subscription_until, paid)


@tagged("post_install", "-at_install")
class TestContractSwitchReasonOnPortal(VendorApiCommon):

    def setUp(self):
        super().setUp()
        # terms that a demo database may already hold would send the portal and the API to the terms page
        self.env["leaders.vendor.terms"].with_context(active_test=False).search([]).write({"active": False})

    def test_the_vendor_reads_why_the_switch_was_rejected(self):
        self.vendor.write({"leaders_contract_model": "commission", "leaders_contract_onboarded": True})
        switch = self.env["leaders.contract.switch"].create({
            "vendor_id": self.vendor.id, "from_model": "commission", "to_model": "subscription"})
        switch.reject_reason = "Zebra reason 4471"
        switch.action_reject()
        self.authenticate(self.owner_user.login, PORTAL_PASSWORD)
        page = self.url_open("/my/vendor/contract")
        self.assertEqual(page.status_code, 200)
        self.assertIn("Zebra reason 4471", page.text)


@tagged("post_install", "-at_install")
class TestApiPriceOnLiveOffer(VendorApiCommon):

    def setUp(self):
        super().setUp()
        # terms that a demo database may already hold would send the portal and the API to the terms page
        self.env["leaders.vendor.terms"].with_context(active_test=False).search([]).write({"active": False})

    def _publish(self):
        self.fbm_offer.product_tmpl_id.write({"marketplace_state": "published", "is_published": True})
        self.fbm_offer.state = "active"

    def test_a_new_price_waits_for_approval_and_the_offer_stays_on_sale(self):
        self._publish()
        url = "%s/offers/%s" % (BASE, self.fbm_offer.id)
        response = self.call("PATCH", url, self.wkey, {"price": 130.0, "submit": True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.fbm_offer.state, "active")
        self.assertEqual(self.fbm_offer.price, 100.0)
        self.assertEqual(self.fbm_offer.product_tmpl_id.marketplace_state, "published")
        self.assertEqual(response.json()["price"], 100.0)
        self.assertEqual(response.json()["pending_price"], 130.0)
        change = self.env["leaders.change.request"].search([
            ("offer_id", "=", self.fbm_offer.id), ("state", "=", "pending")])
        self.assertEqual(len(change), 1)
        change.action_approve()
        self.assertEqual(self.fbm_offer.price, 130.0)
        self.assertIsNone(self.call("GET", url, self.wkey).json()["pending_price"])


@tagged("post_install", "-at_install")
class TestTwoPenalties(PenaltyCommon):

    def _offer_states(self):
        return self.env["leaders.marketplace.offer"].search([("vendor_id", "=", self.vendor.id)]).mapped("state")

    def test_lifting_one_freeze_keeps_the_other(self):
        before = self._offer_states()
        first, second = self._penalty("freeze"), self._penalty("freeze", reason="Another")
        (first | second).with_user(self.manager).action_apply()
        first.with_user(self.manager).action_lift()
        self.assertEqual(self.vendor.vendor_state, "frozen")
        self.assertEqual(set(self._offer_states()), {"suspended"})
        second.with_user(self.manager).action_lift()
        self.assertEqual(self.vendor.vendor_state, "approved")
        self.assertEqual(self._offer_states(), before)

    def test_lifting_a_freeze_keeps_the_ban(self):
        freeze, ban = self._penalty("freeze"), self._penalty("ban", reason="Worse")
        freeze.with_user(self.manager).action_apply()
        ban.with_user(self.manager).action_apply()
        freeze.with_user(self.manager).action_lift()
        self.assertEqual(self.vendor.vendor_state, "banned")
        self.assertFalse(self.owner_user.active)
        self.assertEqual(set(self._offer_states()), {"suspended"})
        ban.with_user(self.manager).action_lift()
        self.assertEqual(self.vendor.vendor_state, "approved")
        self.assertTrue(self.owner_user.active)

    def test_a_freeze_after_a_ban_keeps_the_ban(self):
        self._penalty("ban").with_user(self.manager).action_apply()
        self._penalty("freeze", reason="Too").with_user(self.manager).action_apply()
        self.assertEqual(self.vendor.vendor_state, "banned")

    def test_lifting_a_ban_leaves_the_freeze(self):
        freeze, ban = self._penalty("freeze"), self._penalty("ban", reason="Worse")
        freeze.with_user(self.manager).action_apply()
        ban.with_user(self.manager).action_apply()
        ban.with_user(self.manager).action_lift()
        self.assertEqual(self.vendor.vendor_state, "frozen")
        self.assertTrue(self.owner_user.active)
        self.assertEqual(set(self._offer_states()), {"suspended"})


@tagged("post_install", "-at_install")
class TestReturnIsChargedOnce(ReserveCommon):

    def test_a_return_covered_by_the_reserve_is_not_charged_twice(self):
        """Earn 1000, hold 100, return 60: the vendor is out 60 in all, not 120."""
        self._enable()
        vendor_order = self._earn()
        line = vendor_order.line_ids.filtered(lambda l: not l.is_delivery)[:1]
        ret = self.env["leaders.vendor.return"].create({
            "vendor_order_id": vendor_order.id, "reason": "Damaged",
            "line_ids": [Command.create({"vendor_line_id": line.id, "quantity": 0.6})],
        })
        ret.action_vendor_approve()
        ret.action_receive()
        self.assertEqual(self._available_balance(), 900.0)  # 1000 - 100 held; the 60 came out of the hold
        self._age_the_shipment(vendor_order)
        self.Reserve.cron_release_reserves()
        self.assertEqual(self._available_balance(), 940.0)


@tagged("post_install", "-at_install")
class TestNewMarketplaceProductPrice(MarketplacePortalUserCommon):
    """A new product from the Marketplace menus starts with no price (a quote), not with Odoo's 1.00."""

    ACTIONS = ("power", "equipment", "parts", "services")

    def _context(self, section):
        action = self.env.ref("leaders_marketplace.action_marketplace_products_%s" % section)
        return safe_eval(action.context)

    def test_new_product_from_each_marketplace_menu_has_no_price(self):
        template = self.env["product.template"]
        for section in self.ACTIONS:
            defaults = template.with_context(**self._context(section)).default_get(["list_price"])
            self.assertEqual(defaults["list_price"], 0.0, section)

    def test_other_products_keep_the_standard_default(self):
        self.assertEqual(self.env["product.template"].default_get(["list_price"])["list_price"], 1.0)

    def test_a_published_product_without_a_price_stays_without_one(self):
        context = self._context("equipment")
        template = self.env["product.template"].with_context(**context).create({"name": "No price yet"})
        template.marketplace_state = "published"
        self.assertEqual(template.list_price, 0.0)
