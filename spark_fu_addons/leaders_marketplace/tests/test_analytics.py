"""The market analytics report: the draft built from the data, the rules checked at publish, the endpoint."""
import json
from datetime import timedelta

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tests.common import HttpCase


@tagged("post_install", "-at_install")
class TestAnalytics(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env = cls.env
        env["ir.config_parameter"].sudo().set_param("leaders_marketplace.storefront_rate_limit_exempt_ips", "127.0.0.1")
        env["ir.config_parameter"].sudo().set_param("leaders_marketplace.auth_cookie_secure", "False")
        cls.Snapshot = env["leaders.analytics.snapshot"]
        cls.monday = cls.Snapshot._this_monday()
        cls.inside = cls.monday - timedelta(days=10)  # a day of the eight weeks before this Monday
        env["leaders.analytics.snapshot"].search([]).unlink()
        gen = env.ref("leaders_marketplace.leaders_categ_generators")
        filters = env.ref("leaders_marketplace.leaders_categ_filters")
        brand = env["leaders.brand"].create({"name": "AnBrand"})

        def product(name, categ, price, condition, **extra):
            vals = {"name": name, "public_categ_ids": [(6, 0, categ.ids)], "leaders_brand_id": brand.id,
                    "leaders_source_id": env.ref("leaders_marketplace.leaders_source_original").id,
                    "leaders_condition": condition, "list_price": price, "marketplace_state": "published",
                    "is_published": True, "marketplace_publish_date": fields.Datetime.to_datetime(
                        "%s 09:00:00" % cls.inside)}
            vals.update(extra)
            return env["product.template"].create(vals)
        cls.gen1 = product("An Gen 1", gen, 100000, "used", leaders_capacity=100, leaders_capacity_unit="kva")
        cls.gen2 = product("An Gen 2", gen, 300000, "new", leaders_capacity=200, leaders_capacity_unit="kva")
        cls.gen3 = product("An Gen 3", gen, 500000, "used", leaders_capacity=300, leaders_capacity_unit="kva")
        cls.part = product("An Filter", filters, 500, "new", leaders_part_number="AN1")
        cairo = env["res.country.state"].with_context(lang="en_US").search([("name", "=", "Cairo")], limit=1)
        Request = env["leaders.customer.request"]
        cls.requests = Request
        for tmpl in (cls.gen1, cls.gen1, cls.gen2):
            cls.requests |= Request.create({"kind": "purchase", "title": "x", "product_tmpl_id": tmpl.id,
                                            "state": "pending", "shipping_state_id": cairo.id})
        env["leaders.search.log"].create({"query": "generator", "kind": "power"})
        env.flush_all()
        moment = "%s 10:30:00" % cls.inside
        for table, ids in (("leaders_customer_request", cls.requests.ids),
                           ("leaders_search_log", env["leaders.search.log"].search([]).ids)):
            env.cr.execute("UPDATE %s SET create_date = %%s WHERE id = ANY(%%s)" % table, [moment, ids])
        env.cr.execute("UPDATE leaders_search_log SET create_date = %s", [moment])
        env.invalidate_all()

    def get(self, lang="ar"):
        headers = {"Accept-Language": lang} if lang else {}
        r = self.opener.get(self.base_url() + "/analytics/snapshot", headers=headers, timeout=30)
        return r, (r.json() if r.content and "json" in r.headers.get("Content-Type", "") else None)

    def build(self):
        return self.Snapshot._build_for(self.monday)

    # ------------------------------------------------------------------ the draft
    def test_the_draft_is_built_from_the_data_and_passes_the_rules(self):
        snap = self.build()
        self.assertEqual((snap.state, snap.window_end), ("draft", self.monday - timedelta(days=1)))
        self.assertEqual(snap.window_start, self.monday - timedelta(days=56))
        self.assertEqual(snap._problems(), [])
        d = snap._render("en")
        self.assertEqual(len(d["stats"]), 6)
        self.assertGreaterEqual(d["stats"][0]["value"], 8)  # 3 listings + 1 part + 3 requests + 1 search
        self.assertEqual(d["stats"][3]["value"], 3)         # the requests
        self.assertEqual(d["stats"][4]["value"], 1)         # the search
        self.assertEqual(d["stats"][1]["value"], 3)         # equipment listed (the filter is a part)
        daily = d["daily"]
        self.assertEqual((len(daily["days"]), len(daily["totals"]), daily["weekCount"], daily["groupCount"]), (56, 56, 8, 4))
        self.assertTrue(all(len(g["cells"]) == 56 for g in daily["groups"]))
        self.assertEqual(daily["windowTotal"], sum(daily["totals"]))
        self.assertEqual(sum(1 for g in d["groups"] if g["primary"]), 1)
        self.assertEqual((len(d["pulse"]["weekdays"]), len(d["pulse"]["hours"])), (7, 24))
        self.assertEqual(sum(d["pulse"]["hours"]), d["stats"][0]["value"])
        weeks = d["weeks"]
        self.assertEqual(len(weeks), 8)
        self.assertEqual(sum(w["requests"] for w in weeks), 3)
        prices = [c for c in d["highlights"] if c["kind"] == "ranges"][0]["rows"][0]
        self.assertEqual((prices["listings"], prices["median"], prices["low"], prices["high"]),
                         (3, 300000, 100000, 500000))
        shares = [c for c in d["highlights"] if c["tab"] == "supply" and c["unit"] == "share"][0]["rows"]
        self.assertAlmostEqual(sum(r["value"] for r in shares), 1.0, places=3)
        for tab in ("demand", "supply", "prices", "governorates"):
            self.assertTrue(any(i["tab"] == tab for i in d["insights"]) or any(c["tab"] == tab for c in d["highlights"]), tab)
        self.assertTrue(all("٠" not in i["value"] and "٪" not in i["value"] for i in snap._render("ar")["insights"]))

    def test_the_cells_say_when_a_source_did_not_exist_yet(self):
        daily = self.build()._render("ar")["daily"]
        requests = [g for g in daily["groups"] if g["name"] == "طلبات العملاء"][0]
        self.assertEqual(requests["total"], 3)
        self.assertIsNone(requests["cells"][0])  # the requests did not exist yet on the first day
        index = (self.inside - (self.monday - timedelta(days=56))).days
        self.assertEqual(requests["cells"][index], 3)

    # ------------------------------------------------------------------ publishing
    def test_publishing_checks_the_rules_and_names_the_field(self):
        snap = self.build()
        snap.insight_ids[0].value = "٢١٪"      # Arabic-Indic digits
        snap.hero_lead = ""                    # an empty text
        with self.assertRaises(UserError) as caught:
            snap.action_publish()
        message = str(caught.exception)
        self.assertIn("must use Latin digits", message)
        self.assertIn("heroLead (ar)", message)
        self.assertEqual(snap.state, "draft")
        snap.insight_ids[0].value = "21%"
        snap.hero_lead = "تقرير"
        snap.action_publish()
        self.assertEqual(snap.state, "published")
        self.assertTrue(snap.published_at)

    # ------------------------------------------------------------------ the endpoint
    def test_nothing_published_is_a_json_404_with_cors(self):
        self.build()  # a draft is never returned
        r = self.opener.get(self.base_url() + "/analytics/snapshot", headers={"Origin": "https://spark-fu.com"}, timeout=30)
        self.assertEqual(r.status_code, 404)
        self.assertEqual(r.json(), {"code": "not_found", "message": "No analytics snapshot has been published yet."})
        self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), "https://spark-fu.com")

    def test_the_published_report_in_both_languages_and_the_fallback_to_the_one_before(self):
        first = self.build()
        first.action_publish()
        r, ar = self.get("ar")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["Cache-Control"], "no-store")
        self.assertEqual(ar["stats"][1]["label"], "إعلان معدة من غير تكرار")
        self.assertEqual(ar["daily"]["groups"][0]["name"], "إعلانات المتجر")
        _r, en = self.get("en")
        self.assertEqual(en["stats"][1]["label"], "unique equipment listings")
        self.assertEqual(en["pulse"]["weekdays"][0]["label"], "Monday")
        self.assertEqual(self.get(None)[1]["stats"][1]["label"], "إعلان معدة من غير تكرار")  # no language: ar
        self.assertEqual(self.get("fr")[1]["stats"][1]["label"], "إعلان معدة من غير تكرار")  # unknown: ar
        self.assertEqual(en["publishedAt"], first.published_at.strftime("%Y-%m-%dT%H:%M:%SZ"))
        self.assertEqual(set(en), {"publishedAt", "heroLead", "stats", "daily", "insightsLead", "insights", "pulse",
                                   "highlightsLead", "highlights", "groupsLead", "groups", "groupsNotes", "weeklyLead", "weeks"})
        # a newer one replaces it; unpublishing it brings the first back
        second = self.Snapshot.create({"week_start": self.monday - timedelta(days=7), "payload": first.payload,
                                       "hero_lead": "ثانٍ", "hero_lead_en": "Second", "daily_lead": "x", "daily_lead_en": "x",
                                       "insights_lead": "x", "insights_lead_en": "x", "pulse_lead": "x", "pulse_lead_en": "x",
                                       "highlights_lead": "x", "highlights_lead_en": "x", "groups_lead": "x", "groups_lead_en": "x",
                                       "weekly_lead": "x", "weekly_lead_en": "x", "groups_notes": "x", "groups_notes_en": "x"})
        for insight in first.insight_ids:
            insight.copy({"snapshot_id": second.id})
        second.action_publish()
        self.assertEqual(self.get("en")[1]["heroLead"], "Second")
        second.action_unpublish()
        self.assertNotEqual(self.get("en")[1]["heroLead"], "Second")

    def test_the_weekly_job_builds_one_draft_and_leaves_an_edited_one_alone(self):
        self.Snapshot._cron_build_weekly()
        snap = self.Snapshot.search([("week_start", "=", self.monday)])
        self.assertEqual((len(snap), snap.state), (1, "draft"))
        snap.hero_lead = "كلمات مكتوبة بيد إنسان"
        self.Snapshot._cron_build_weekly()
        self.assertEqual(snap.hero_lead, "كلمات مكتوبة بيد إنسان")

    def test_the_overview_is_short_and_the_full_numbers_are_in_their_own_tab(self):
        snap = self.build()
        head = str(snap.with_context(lang="en_US").summary_html)
        self.assertIn("Ready to publish", head)  # the first thing a person needs to know
        self.assertIn("What the report says", head)
        self.assertIn("records analysed", head)
        self.assertNotIn('"stats"', head)  # no raw JSON
        self.assertNotIn("Where the numbers come from", head)  # that is in the other tab
        details = str(snap.with_context(lang="en_US").details_html)
        for text in ("Where the numbers come from", "Week by week", "When the activity happens", "Marketplace listings",
                     "What sellers ask", "Median (EGP)"):
            self.assertIn(text, details)
        self.env["res.lang"]._activate_lang("ar_001")
        arabic = str(snap.with_context(lang="ar_001").details_html)
        self.assertIn("من أين جاءت الأرقام", arabic)
        self.assertIn("إعلانات المتجر", arabic)
        self.assertIn("جاهز للنشر", str(snap.with_context(lang="ar_001").summary_html))
