"""Market analytics: a report the back office publishes, read by ``GET /analytics/snapshot``.

The numbers are Spark Fu's own, computed from its marketplace (listings, customer requests, sell/rent submissions
and store searches). A job builds a draft every Monday from the eight full weeks before it, with every number filled
and the sentences pre-written in Arabic and English; a person can reword them, then publishes. Publishing checks the
rules of the contract and names the field that breaks one. The newest published snapshot is what the endpoint returns.
"""
import json
import re
import statistics
from collections import Counter
from datetime import date, datetime, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

CAIRO = pytz.timezone("Africa/Cairo")
WEEKS = 8
TABS = ("demand", "supply", "prices", "governorates")
LATIN = re.compile(r"[٠-٩۰-۹٪]")  # Arabic-Indic digits and the Arabic percent sign
MARKUP = re.compile(r"[<>]|\*\*|^#", re.M)
WEEKDAYS = [("الاثنين", "Monday"), ("الثلاثاء", "Tuesday"), ("الأربعاء", "Wednesday"), ("الخميس", "Thursday"),
            ("الجمعة", "Friday"), ("السبت", "Saturday"), ("الأحد", "Sunday")]
CONDITION_LABELS = {"new": ("جديد", "New"), "used": ("مستعمل", "Used"), "refurbished": ("مجدد", "Refurbished")}
# the sources counted: (key, Arabic name, English name)
SOURCES = (("listings", "إعلانات المتجر", "Marketplace listings"),
           ("requests", "طلبات العملاء", "Customer requests"),
           ("submissions", "طلبات بيع وتأجير المعدات", "Sell or rent submissions"),
           ("searches", "عمليات البحث في المتجر", "Store searches"))
STAT_LABELS = (("عملية اتحلّلت", "records analysed"), ("إعلان معدة من غير تكرار", "unique equipment listings"),
               ("بايع مختلف", "distinct sellers"), ("طلب شراء أو إيجار أو عرض سعر", "buy, rent or quote requests"),
               ("عملية بحث", "searches made"), ("عملية يومياً", "records a day"))
TEXT_FIELDS = ("hero_lead", "daily_lead", "insights_lead", "pulse_lead", "highlights_lead", "groups_lead", "weekly_lead",
               "groups_notes")


def _pair(ar, en):
    return {"ar": ar, "en": en}


def _short(value, lang):
    """A price as the insights say it: ``680K`` / ``1.2M`` in English, ``680 ألف`` / ``1.2 مليون`` in Arabic."""
    if value >= 1_000_000:
        n = round(value / 1_000_000, 1)
        n = int(n) if n == int(n) else n
        return ("%s مليون" if lang == "ar" else "%sM") % n
    n = int(round(value / 1000.0))
    return ("%s ألف" if lang == "ar" else "%sK") % n


class AnalyticsSnapshot(models.Model):
    _name = "leaders.analytics.snapshot"
    _description = "Market Analytics Snapshot"
    _inherit = ["mail.thread", "leaders.backoffice.mixin"]
    _order = "week_start desc, id desc"

    name = fields.Char(compute="_compute_name", store=True)
    week_start = fields.Date("Built on (Monday)", required=True, index=True, readonly=True)
    window_start = fields.Date(readonly=True)
    window_end = fields.Date(readonly=True)
    state = fields.Selection([("draft", "Draft"), ("published", "Published"), ("unpublished", "Unpublished")],
                             default="draft", required=True, tracking=True, index=True)
    published_at = fields.Datetime(readonly=True, copy=False, index=True)
    payload = fields.Text("Numbers", readonly=True, help="JSON: every number and label of the report, computed.")
    hero_lead = fields.Text("Hero (Arabic)")
    hero_lead_en = fields.Text("Hero (English)")
    daily_lead = fields.Text("Daily grid (Arabic)")
    daily_lead_en = fields.Text("Daily grid (English)")
    insights_lead = fields.Text("Findings (Arabic)")
    insights_lead_en = fields.Text("Findings (English)")
    pulse_lead = fields.Text("Market pulse (Arabic)")
    pulse_lead_en = fields.Text("Market pulse (English)")
    highlights_lead = fields.Text("Charts (Arabic)")
    highlights_lead_en = fields.Text("Charts (English)")
    groups_lead = fields.Text("Sources (Arabic)")
    groups_lead_en = fields.Text("Sources (English)")
    weekly_lead = fields.Text("Week by week (Arabic)")
    weekly_lead_en = fields.Text("Week by week (English)")
    groups_notes = fields.Text("Source notes (Arabic)", help="One note per line.")
    groups_notes_en = fields.Text("Source notes (English)", help="One note per line.")
    insight_ids = fields.One2many("leaders.analytics.insight", "snapshot_id", "Findings", copy=True)
    summary_html = fields.Html("Overview", compute="_compute_summary", sanitize=False,
                               help="The numbers of the report, as a person reads them.")

    _sql_constraints = [("week_unique", "unique(week_start)", "A snapshot of this week already exists.")]

    @api.depends("week_start", "state")
    def _compute_name(self):
        for rec in self:
            rec.name = _("Report of %s", rec.week_start) if rec.week_start else _("New report")

    # ------------------------------------------------------------------------------------------ the overview
    @api.depends("payload")
    @api.depends_context("lang")
    def _compute_summary(self):
        for rec in self:
            rec.summary_html = rec._summary() if rec.payload else False

    def _summary(self):
        """The numbers of the report as plain tables and tiles, in the language of the person looking at it."""
        from markupsafe import Markup, escape
        self.ensure_one()
        ar = (self.env.lang or "").startswith("ar")
        i = 0 if ar else 1
        T = lambda a, e: a if ar else e  # noqa: E731
        d = json.loads(self.payload)

        def num(value):
            return escape("{:,}".format(value) if isinstance(value, int) else value)

        def name(pair):
            return escape(pair["ar" if ar else "en"])

        def table(headers, rows):
            head = Markup("").join(Markup("<th>%s</th>") % h for h in headers)
            body = Markup("").join(Markup("<tr>%s</tr>") % Markup("").join(Markup("<td>%s</td>") % c for c in row) for row in rows)
            return Markup('<table class="table table-sm table-striped"><thead><tr>%s</tr></thead><tbody>%s</tbody></table>') % (head, body)

        tiles = Markup("").join(
            Markup('<div class="col-6 col-md-4 col-lg-2 mb-2"><div class="border rounded p-2 text-center">'
                   '<div class="fs-3 fw-bold">%s</div><div class="small text-muted">%s</div></div></div>')
            % (num(value), STAT_LABELS[n][i]) for n, value in enumerate(d["stats"]))
        parts = [Markup('<h4>%s</h4><div class="row">%s</div>') % (T("الأرقام الرئيسية", "Main figures"), tiles),
                 Markup("<p class='text-muted'>%s</p>") % T(
                     "الفترة: %s إلى %s. كل الأرقام من بيانات سبارك فو نفسها." % (self.window_start, self.window_end),
                     "Period: %s to %s. All the numbers are Spark Fu's own data." % (self.window_start, self.window_end))]
        parts.append(Markup("<h4>%s</h4>") % T("المصادر", "Sources"))
        parts.append(table([T("المصدر", "Source"), T("العمليات", "Records"), T("من", "From"), T("إلى", "To"), T("الرئيسي", "Main")],
                           [(name(g["name"]), num(g["postsRead"]), g["from"], g["to"], "✔" if g["primary"] else "") for g in d["groups"]]))
        parts.append(Markup("<h4>%s</h4>") % T("أسبوعاً بأسبوع", "Week by week"))
        parts.append(table([T("بداية الأسبوع", "Week starting"), T("كل العمليات", "All records"), T("معروض", "Offered"), T("مطلوب", "Requested")],
                           [(w["weekStart"], num(w["posts"]), num(w["offers"]), num(w["requests"])) for w in d["weeks"]]))
        for card in d["highlights"]:
            title = escape(card["title"]["ar" if ar else "en"])
            parts.append(Markup("<h4>%s</h4>") % title)
            if card["kind"] == "ranges":
                parts.append(table([T("النوع", "Class"), T("إعلانات بسعر", "Listings with a price"), T("الوسيط (جنيه)", "Median (EGP)"),
                                    T("الأدنى المعتاد", "Usual low"), T("الأعلى المعتاد", "Usual high")],
                                   [(name(r["label"]), num(r["listings"]), num(r["median"]), num(r["low"]), num(r["high"]))
                                    for r in card["rows"]]))
            else:
                share = card["unit"] == "share"
                parts.append(table([T("البند", "Item"), T("النسبة", "Share") if share else T("العدد", "Count")],
                                   [(name(r["label"]), "%s%%" % round(r["value"] * 100) if share else num(r["value"]))
                                    for r in card["rows"]]))
        return Markup("").join(parts)

    # ------------------------------------------------------------------------------------------ building
    @api.model
    def _ar_code(self):
        lang = self.env["res.lang"].sudo().search([("code", "like", "ar%"), ("active", "=", True)], limit=1)
        return lang.code or None

    def _names(self, record):
        """``{"ar": ..., "en": ...}`` names of a translatable record."""
        code = self._ar_code()
        en = record.with_context(lang="en_US").name or record.name or ""
        ar = (record.with_context(lang=code).name if code else None) or en
        return _pair(ar, en)

    def _class_of(self, tmpl):
        """The equipment class of a product: its subcategory (the same rule as the storefront)."""
        for categ in tmpl.public_categ_ids:
            if categ.parent_id and categ.leaders_slug:
                return categ
        return tmpl.public_categ_ids[:1]

    @staticmethod
    def _cairo(moment):
        return pytz.utc.localize(moment).astimezone(CAIRO)

    @api.model
    def _build_for(self, monday):
        """Build (or rebuild, while still a draft) the snapshot of the eight full weeks before ``monday``."""
        existing = self.sudo().search([("week_start", "=", monday)], limit=1)
        if existing and existing.state != "draft":
            return existing
        data = self._compute(monday)
        vals = {"week_start": monday, "window_start": data["window"]["start"], "window_end": data["window"]["end"],
                "payload": json.dumps(data["payload"], ensure_ascii=False)}
        record = existing or self.sudo().create(dict(vals, **self._default_texts(data)))
        if existing:
            existing.write(dict(vals, **self._default_texts(data)))
            existing.insight_ids.unlink()
        for seq, insight in enumerate(data["insights"], start=1):
            self.env["leaders.analytics.insight"].sudo().create(dict(insight, snapshot_id=record.id, sequence=seq))
        return record

    @api.model
    def _compute(self, monday):
        env = self.env
        end = monday - timedelta(days=1)
        start = monday - timedelta(days=7 * WEEKS)
        days = [start + timedelta(days=i) for i in range(7 * WEEKS)]
        lo = datetime.combine(start, datetime.min.time()) - timedelta(hours=3)  # a little early: Cairo is ahead of UTC
        hi = datetime.combine(monday, datetime.min.time()) + timedelta(hours=3)
        Template, Request = env["product.template"].sudo(), env["leaders.customer.request"].sudo()
        Listing, Log = env["leaders.equipment.listing"].sudo(), env["leaders.search.log"].sudo()

        def in_window(moment):
            return moment and start <= self._cairo(moment).date() <= end

        # one event = (source, Cairo datetime, product or None, governorate state or None)
        events = []
        listings = Template.search([("leaders_kind", "!=", False), ("marketplace_publish_date", ">=", lo),
                                    ("marketplace_publish_date", "<", hi)])
        for tmpl in listings:
            if in_window(tmpl.marketplace_publish_date):
                events.append(("listings", self._cairo(tmpl.marketplace_publish_date), tmpl, None))
        requests = Request.search([("kind", "in", ("quote", "purchase", "rent")), ("create_date", ">=", lo),
                                   ("create_date", "<", hi)])
        for req in requests:
            if in_window(req.create_date):
                events.append(("requests", self._cairo(req.create_date), req.product_tmpl_id or None,
                               req.shipping_state_id if "shipping_state_id" in req._fields else None))
        for sub in Listing.search([("create_date", ">=", lo), ("create_date", "<", hi)]):
            if in_window(sub.create_date):
                events.append(("submissions", self._cairo(sub.create_date), None, None))
        for log in Log.search([("create_date", ">=", lo), ("create_date", "<", hi)]):
            if in_window(log.create_date):
                events.append(("searches", self._cairo(log.create_date), None, None))

        first_ever = {}
        for key, model, domain in (("listings", Template, [("leaders_kind", "!=", False), ("marketplace_publish_date", "!=", False)]),
                                   ("requests", Request, [("kind", "in", ("quote", "purchase", "rent"))]),
                                   ("submissions", Listing, []), ("searches", Log, [])):
            field = "marketplace_publish_date" if key == "listings" else "create_date"
            first = model.search(domain, order="%s asc" % field, limit=1)
            first_ever[key] = self._cairo(first[field]).date() if first and first[field] else None

        # ---- the day-by-day grid and the sources table
        per_day = {key: Counter() for key, _a, _e in SOURCES}
        for key, moment, _t, _s in events:
            per_day[key][moment.date()] += 1
        daily_groups, groups = [], []
        for key, ar, en in SOURCES:
            total = sum(per_day[key].values())
            began = first_ever[key]
            cells = [None if (began is None or d < began) else per_day[key].get(d, 0) for d in days]
            seen = sorted(per_day[key])
            daily_groups.append({"name": _pair(ar, en), "total": total, "cells": cells})
            groups.append({"name": _pair(ar, en), "primary": False, "members": 0, "postsRead": total,
                           "from": str(seen[0] if seen else start), "to": str(seen[-1] if seen else end)})
        max(groups, key=lambda g: g["postsRead"])["primary"] = True
        totals = [sum(c for g in daily_groups for c in [g["cells"][i]] if isinstance(c, int)) for i in range(len(days))]
        window_total = sum(totals)
        last_post = max((e[1] for e in events), default=None)
        daily = {"groupCount": len(groups), "weekCount": WEEKS, "windowTotal": window_total,
                 "lastWeekTotal": sum(totals[-7:]), "days": [str(d) for d in days], "totals": totals,
                 "groups": daily_groups,
                 "lastPostAt": (last_post.astimezone(pytz.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if last_post
                                else datetime.combine(end, datetime.min.time()).strftime("%Y-%m-%dT%H:%M:%SZ"))}

        # ---- the numbers of the headline strip
        equipment = Template.search([("leaders_kind", "!=", False), ("leaders_kind", "!=", "part"),
                                     ("is_published", "=", True), ("marketplace_state", "=", "published")])
        sellers = {t.marketplace_owner_vendor_id.id or 0 for t in equipment}
        by_source = Counter(e[0] for e in events)
        request_count = by_source["requests"]
        stats = [window_total, len(equipment), len(sellers), request_count, by_source["searches"],
                 round(window_total / float(len(days)), 1)]

        week_offers, week_requests = [0] * WEEKS, [0] * WEEKS
        for key, moment, _t, _s in events:
            index = (moment.date() - start).days // 7
            if key in ("listings", "submissions"):
                week_offers[index] += 1
            elif key == "requests":
                week_requests[index] += 1

        # ---- the market pulse
        weekly = [{"weekStart": str(days[i * 7]), "posts": sum(totals[i * 7: i * 7 + 7])} for i in range(WEEKS)]
        weekday_counts, hour_counts = Counter(), Counter()
        for _k, moment, _t, _s in events:
            weekday_counts[moment.weekday()] += 1
            hour_counts[moment.hour] += 1
        classed = [(self._class_of(t), t) for _k, _m, t, _s in events if t]
        class_counts = Counter(c.id for c, _t in classed if c)
        class_names = {c.id: self._names(c) for c, _t in classed if c}
        total_classed = sum(class_counts.values())
        categories = [{"label": class_names[cid], "share": round(n / float(total_classed), 4)}
                      for cid, n in class_counts.most_common(6)] if total_classed else []
        pulse = {"categories": categories, "weekly": weekly,
                 "weekdays": [{"label": _pair(*WEEKDAYS[i]), "value": weekday_counts.get(i, 0)} for i in range(7)],
                 "hours": [hour_counts.get(h, 0) for h in range(24)]}

        # ---- the charts
        eq_counts, eq_prices, eq_names = Counter(), {}, {}
        for tmpl in equipment:
            categ = self._class_of(tmpl)
            if not categ:
                continue
            eq_counts[categ.id] += 1
            eq_names[categ.id] = self._names(categ)
            if tmpl.list_price > 0:
                eq_prices.setdefault(categ.id, []).append(tmpl.list_price)
        total_eq = sum(eq_counts.values())
        supply_rows = [{"label": eq_names[cid], "value": round(n / float(total_eq), 4)}
                       for cid, n in eq_counts.most_common()] if total_eq else []
        condition = Counter(t.leaders_condition for t in equipment if t.leaders_condition)
        condition_rows = [{"label": _pair(*CONDITION_LABELS[c]), "value": n} for c, n in condition.most_common()]
        price_rows = []
        for cid, values in sorted(eq_prices.items(), key=lambda kv: -len(kv[1])):
            values = sorted(values)
            low, median, high = self._percentiles(values)
            price_rows.append({"label": eq_names[cid], "listings": len(values), "median": median, "low": low, "high": high})
        demand_counts, demand_names = Counter(), {}
        for _k, _m, tmpl, _s in events:
            if _k == "requests" and tmpl:
                categ = self._class_of(tmpl)
                if categ:
                    demand_counts[categ.id] += 1
                    demand_names[categ.id] = self._names(categ)
        demand_rows = [{"label": demand_names[cid], "value": n} for cid, n in demand_counts.most_common()]
        gov_counts, gov_names = Counter(), {}
        from ..controllers.vendor_apply import GOVERNORATES_AR
        for key, _m, _t, state in events:
            if key == "requests" and state:
                gov_counts[state.id] += 1
                en = state.with_context(lang="en_US").name or ""
                gov_names[state.id] = _pair(GOVERNORATES_AR.get(state.code) or en, en)
        total_gov = sum(gov_counts.values())
        gov_rows = [{"label": gov_names[sid], "value": round(n / float(total_gov), 4)}
                    for sid, n in gov_counts.most_common()] if total_gov else []
        highlights = []
        if supply_rows:
            highlights.append({"kind": "bars", "tab": "supply", "unit": "share",
                               "title": _pair("إيه المعروض حسب نوع المعدة", "What is offered, by equipment class"),
                               "subtitle": _pair("نسبة كل نوع من المعدات المنشورة حالياً",
                                                 "The share of each class among the equipment listed now"),
                               "rows": supply_rows})
        if condition_rows:
            highlights.append({"kind": "bars", "tab": "supply", "unit": "count",
                               "title": _pair("جديد ولا مستعمل", "New or used"),
                               "subtitle": _pair("عدد المعدات المنشورة حسب حالتها", "Listed equipment by condition"),
                               "rows": condition_rows})
        if price_rows:
            highlights.append({"kind": "ranges", "tab": "prices",
                               "title": _pair("البايعين بيطلبوا كام", "What sellers ask"),
                               "subtitle": _pair("الوسيط ونطاق الأسعار (من الربع الأول للربع الثالث) بالجنيه",
                                                 "The median and the usual range (25th to 75th percentile), in pounds"),
                               "rows": price_rows})
        if demand_rows:
            highlights.append({"kind": "bars", "tab": "demand", "unit": "count",
                               "title": _pair("إيه المطلوب حسب نوع المعدة", "What is requested, by equipment class"),
                               "subtitle": _pair("عدد طلبات الشراء أو الإيجار أو عرض السعر خلال الفترة",
                                                 "Buy, rent and quote requests in the period"),
                               "rows": demand_rows})
        if gov_rows:
            highlights.append({"kind": "bars", "tab": "governorates", "unit": "share",
                               "title": _pair("الطلبات جاية من فين", "Where the requests come from"),
                               "subtitle": _pair("نسبة كل محافظة من الطلبات", "The share of each governorate"),
                               "rows": gov_rows})

        payload = {"stats": stats, "daily": daily, "pulse": pulse, "highlights": highlights, "groups": groups,
                   "weeks": [{"weekStart": w["weekStart"], "posts": w["posts"], "offers": week_offers[i],
                              "requests": week_requests[i]} for i, w in enumerate(weekly)],
                   "figures": {"supplyTop": supply_rows[:1], "conditionRows": condition_rows, "priceRows": price_rows[:1],
                               "demandTop": demand_rows[:1], "govTop": gov_rows[:1], "requests": request_count,
                               "sellers": len(sellers), "priced": sum(len(v) for v in eq_prices.values()),
                               "equipment": len(equipment)}}
        return {"window": {"start": start, "end": end}, "payload": payload, "insights": self._insights(payload),
                "first_ever": first_ever}

    @staticmethod
    def _percentiles(values):
        """``(25th, median, 75th)`` of sorted prices, whole pounds, with ``low <= median <= high``."""
        median = statistics.median(values)
        if len(values) >= 4:
            q = statistics.quantiles(values, n=4, method="inclusive")
            low, high = q[0], q[2]
        else:
            low, high = values[0], values[-1]
        low, median, high = int(round(low)), int(round(median)), int(round(high))
        return min(low, median), median, max(high, median)

    @api.model
    def _insights(self, payload):
        """The findings, worded from the numbers in both languages. A person can reword them before publishing."""
        fig = payload["figures"]
        out = []

        def add(tab, ar_value, en_value, label, body):
            out.append({"tab": tab, "value": ar_value, "value_en": en_value, "label": label[0], "label_en": label[1],
                        "body": body[0], "body_en": body[1]})
        if fig["supplyTop"]:
            row = fig["supplyTop"][0]
            pct = "%d%%" % round(row["value"] * 100)
            add("supply", pct, pct, ("من المعدات المنشورة من نوع %s" % row["label"]["ar"],
                                     "of the listed equipment is %s" % row["label"]["en"]),
                ("أكبر نوع معروض حالياً على المتجر هو %s." % row["label"]["ar"],
                 "%s is the largest class on offer now." % row["label"]["en"]))
        used = sum(r["value"] for r in fig["conditionRows"] if r["label"]["en"] != "New")
        total = sum(r["value"] for r in fig["conditionRows"])
        if total:
            pct = "%d%%" % round(used * 100.0 / total)
            add("supply", pct, pct, ("من المعدات المنشورة مستعملة أو مجددة", "of the listed equipment is used or refurbished"),
                ("نسبة المعدات غير الجديدة بين كل ما هو منشور.", "The share of equipment that is not new among all that is listed."))
        add("supply", str(fig["sellers"]), str(fig["sellers"]), ("بائع بيعرض معدات على المتجر", "sellers list equipment here"),
            ("عدد من يعرضون معدات منشورة حالياً.", "The number of sellers with equipment listed now."))
        if fig["priceRows"]:
            row = fig["priceRows"][0]
            add("prices", "%s جنيه" % _short(row["median"], "ar"), "EGP %s" % _short(row["median"], "en"),
                ("وسيط سعر %s المعروض" % row["label"]["ar"], "median asking price for %s" % row["label"]["en"]),
                ("هذا السعر في منتصف الأسعار المعروضة، %s إعلانات بسعر." % row["listings"],
                 "Half of the prices asked are below it; %s listings show a price." % row["listings"]))
        priced_pct = "%d%%" % round(100.0 * fig["priced"] / fig["equipment"]) if fig["equipment"] else "0%"
        add("prices", priced_pct, priced_pct, ("من المعدات المنشورة عليها سعر", "of the listed equipment shows a price"),
            ("الباقي يُطلب بعرض سعر.", "The rest is asked for with a quote."))
        if fig["demandTop"]:
            row = fig["demandTop"][0]
            add("demand", str(row["value"]), str(row["value"]), ("طلب على %s" % row["label"]["ar"],
                                                                 "requests for %s" % row["label"]["en"]),
                ("أكثر نوع مطلوب خلال الفترة.", "The most requested class in the period."))
        add("demand", str(fig["requests"]), str(fig["requests"]),
            ("طلب شراء أو إيجار أو عرض سعر خلال الفترة", "buy, rent or quote requests in the period"),
            ("كل الطلبات التي أرسلها العملاء.", "All the requests customers sent."))
        if fig["govTop"]:
            row = fig["govTop"][0]
            pct = "%d%%" % round(row["value"] * 100)
            add("governorates", pct, pct, ("من الطلبات من %s" % row["label"]["ar"], "of the requests come from %s" % row["label"]["en"]),
                ("أكبر محافظة من حيث الطلبات.", "The governorate with the most requests."))
        else:
            add("governorates", "0", "0", ("طلب بمحافظة معروفة خلال الفترة", "requests with a known governorate in the period"),
                ("لم تصل بعد طلبات كافية تحمل محافظة.", "Not enough requests with a governorate yet."))
        return out

    def _default_texts(self, data):
        """The sentences of a new draft, in both languages, from the numbers."""
        p, daily = data["payload"], data["payload"]["daily"]
        start, end = data["window"]["start"], data["window"]["end"]
        began = min((d for d in data["first_ever"].values() if d), default=None)
        return {
            "hero_lead": "تقرير عن سوق المعدات من بيانات سبارك فو نفسها: الإعلانات المنشورة وطلبات العملاء وعمليات البحث خلال آخر %s أسابيع كاملة." % WEEKS,
            "hero_lead_en": "A report on the equipment market from Spark Fu's own data: the listings, the customer requests and the searches of the last %s full weeks." % WEEKS,
            "daily_lead": "عدد العمليات كل يوم من %s إلى %s، لكل مصدر. المربع الفاضي معناه إن المصدر لم يكن يعمل بعد." % (start, end),
            "daily_lead_en": "The records of each day from %s to %s, by source. An empty square means the source did not exist yet." % (start, end),
            "insights_lead": "أهم ما تقوله الأرقام.",
            "insights_lead_en": "The main things the numbers say.",
            "pulse_lead": "إزاي النشاط بيتوزع على الأنواع وأيام الأسبوع وساعات اليوم (بتوقيت القاهرة).",
            "pulse_lead_en": "How the activity spreads over the classes, the days of the week and the hours of the day (Cairo time).",
            "highlights_lead": "رسم لكل تبويب: المعروض والمطلوب والأسعار والمحافظات.",
            "highlights_lead_en": "One chart for each tab: what is offered, what is requested, the prices and the governorates.",
            "groups_lead": "المصادر اللي اتحسبت منها الأرقام، كلها من بيانات سبارك فو.",
            "groups_lead_en": "The sources the numbers are counted from, all of them Spark Fu's own data.",
            "weekly_lead": "الأرقام أسبوع بأسبوع: كل العمليات والمعروض والمطلوب.",
            "weekly_lead_en": "The numbers week by week: all records, what was offered and what was requested.",
            "groups_notes": "الأرقام من سبارك فو نفسها، وليست من مصدر خارجي.\nالتغطية بدأت في %s." % (began or start),
            "groups_notes_en": "The numbers are Spark Fu's own, not from an outside source.\nThe data starts on %s." % (began or start),
        }

    # ------------------------------------------------------------------------------------------ the answer
    def _render(self, lang):
        """The ``AnalyticsSnapshot`` of the contract in ``lang`` (``ar`` or ``en``)."""
        self.ensure_one()
        data = json.loads(self.payload or "{}")

        def text(name):
            return (self[name if lang == "ar" else name + "_en"] or "").strip()

        def lab(pair):
            return pair[lang]
        daily = dict(data["daily"])
        daily["lead"] = text("daily_lead")
        daily["groups"] = [{"name": lab(g["name"]), "total": g["total"], "cells": [("gap" if c == "gap" else c) for c in g["cells"]]}
                           for g in data["daily"]["groups"]]
        daily = {k: daily[k] for k in ("groupCount", "weekCount", "lead", "windowTotal", "lastWeekTotal", "days",
                                       "totals", "groups", "lastPostAt")}
        pulse = {"lead": text("pulse_lead"),
                 "categories": [{"label": lab(c["label"]), "share": c["share"]} for c in data["pulse"]["categories"]],
                 "weekly": data["pulse"]["weekly"],
                 "weekdays": [{"label": lab(w["label"]), "value": w["value"]} for w in data["pulse"]["weekdays"]],
                 "hours": data["pulse"]["hours"]}
        highlights = []
        for card in data["highlights"]:
            out = {"kind": card["kind"], "tab": card["tab"], "title": lab(card["title"]), "subtitle": lab(card["subtitle"])}
            if card["kind"] == "bars":
                out["unit"] = card["unit"]
                out["rows"] = [{"label": lab(r["label"]), "value": r["value"]} for r in card["rows"]]
            else:
                out["rows"] = [{"label": lab(r["label"]), "listings": r["listings"], "median": r["median"],
                                "low": r["low"], "high": r["high"]} for r in card["rows"]]
            highlights.append(out)
        suffix = "" if lang == "ar" else "_en"
        notes = [n.strip() for n in (self["groups_notes" + suffix] or "").splitlines() if n.strip()]
        return {
            "publishedAt": (self.published_at or fields.Datetime.now()).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "heroLead": text("hero_lead"),
            "stats": [{"value": value, "label": STAT_LABELS[i][0 if lang == "ar" else 1]}
                      for i, value in enumerate(data["stats"])],
            "daily": daily, "insightsLead": text("insights_lead"),
            "insights": [{"value": (i["value"] if lang == "ar" else i["value_en"]) or "", "label": (i["label"] if lang == "ar" else i["label_en"]) or "",
                          "body": (i["body"] if lang == "ar" else i["body_en"]) or "", "tab": i["tab"]}
                         for i in self.insight_ids.sorted("sequence")],
            "pulse": pulse, "highlightsLead": text("highlights_lead"), "highlights": highlights,
            "groupsLead": text("groups_lead"),
            "groups": [{"name": lab(g["name"]), "primary": g["primary"], "members": g["members"], "postsRead": g["postsRead"],
                        "from": g["from"], "to": g["to"]} for g in data["groups"]],
            "groupsNotes": notes, "weeklyLead": text("weekly_lead"), "weeks": data["weeks"],
        }

    # ------------------------------------------------------------------------------------------ the rules
    def _problems(self):
        """Every rule of the contract that the snapshot breaks, as ``(field, what is wrong)``, for both languages."""
        self.ensure_one()
        bad = []
        for lang in ("ar", "en"):
            d = self._render(lang)
            tag = lambda field: "%s (%s)" % (field, lang)  # noqa: E731
            if len(d["stats"]) != 6:
                bad.append((tag("stats"), "must have exactly 6 entries"))
            if len(d["pulse"]["weekdays"]) != 7:
                bad.append((tag("pulse.weekdays"), "must have exactly 7 entries"))
            if len(d["pulse"]["hours"]) != 24:
                bad.append((tag("pulse.hours"), "must have exactly 24 entries"))
            n = len(d["daily"]["days"])
            if len(d["daily"]["totals"]) != n or any(len(g["cells"]) != n for g in d["daily"]["groups"]):
                bad.append((tag("daily"), "totals and cells must have the length of days"))
            if d["daily"]["groupCount"] != len(d["daily"]["groups"]):
                bad.append((tag("daily.groupCount"), "must equal the number of groups"))
            if n != d["daily"]["weekCount"] * 7:
                bad.append((tag("daily.days"), "must have weekCount x 7 entries"))
            if sum(1 for g in d["groups"] if g["primary"]) != 1:
                bad.append((tag("groups"), "exactly one source must be primary"))
            for field, items in (("pulse.categories", d["pulse"]["categories"]),):
                if sum(i["share"] for i in items) > 1.0001 or any(not 0 <= i["share"] <= 1 for i in items):
                    bad.append((tag(field), "shares must be between 0 and 1 and add up to at most 1"))
            for card in d["highlights"]:
                if card["kind"] == "bars" and card["unit"] == "share" and (
                        sum(r["value"] for r in card["rows"]) > 1.0001 or any(not 0 <= r["value"] <= 1 for r in card["rows"])):
                    bad.append((tag("highlights: %s" % card["title"]), "shares must add up to at most 1"))
                if card["kind"] == "ranges" and any(not r["low"] <= r["median"] <= r["high"] for r in card["rows"]):
                    bad.append((tag("highlights: %s" % card["title"]), "low <= median <= high"))
                labels = [r["label"] for r in card["rows"]]
                if len(labels) != len(set(labels)):
                    bad.append((tag("highlights: %s" % card["title"]), "labels must be unique"))
            for field, items in (("stats", [s["label"] for s in d["stats"]]), ("groups", [g["name"] for g in d["groups"]]),
                                 ("daily.groups", [g["name"] for g in d["daily"]["groups"]]),
                                 ("pulse.categories", [c["label"] for c in d["pulse"]["categories"]]),
                                 ("pulse.weekdays", [w["label"] for w in d["pulse"]["weekdays"]])):
                if len(items) != len(set(items)):
                    bad.append((tag(field), "labels must be unique"))
            for lead in ("heroLead", "insightsLead", "highlightsLead", "groupsLead", "weeklyLead"):
                if not d[lead]:
                    bad.append((tag(lead), "must not be empty"))
            for lead, value in (("daily.lead", d["daily"]["lead"]), ("pulse.lead", d["pulse"]["lead"])):
                if not value:
                    bad.append((tag(lead), "must not be empty"))
            texts = [d["heroLead"], d["insightsLead"], d["highlightsLead"], d["groupsLead"], d["weeklyLead"],
                     d["daily"]["lead"], d["pulse"]["lead"]] + d["groupsNotes"]
            for i in d["insights"]:
                texts += [i["label"], i["body"], i["value"]]
                if not (i["label"] and i["body"] and i["value"]):
                    bad.append((tag("insights"), "every finding needs a value, a label and a text"))
                if LATIN.search(i["value"]):
                    bad.append((tag("insights.value %s" % i["value"]), "must use Latin digits"))
                if i["tab"] not in TABS:
                    bad.append((tag("insights.tab"), "must be one of %s" % ", ".join(TABS)))
            if any(MARKUP.search(t) for t in texts):
                bad.append((tag("texts"), "plain text only: no HTML or Markdown"))
            for tab in TABS:
                if not any(c["tab"] == tab for c in d["highlights"]) and not any(i["tab"] == tab for i in d["insights"]):
                    bad.append((tag("tab %s" % tab), "needs at least one chart or one finding"))
            for w in d["weeks"]:
                if date.fromisoformat(w["weekStart"]).weekday() != 0:
                    bad.append((tag("weeks"), "a week starts on a Monday"))
        return bad

    def action_publish(self):
        self._leaders_check_backoffice("reviewer")
        for rec in self:
            if rec.state == "published":
                continue
            bad = rec._problems()
            if bad:
                raise UserError(_("The report cannot be published:\n%s", "\n".join("- %s: %s" % b for b in bad)))
            rec.write({"state": "published", "published_at": fields.Datetime.now()})
        return True

    def action_unpublish(self):
        self._leaders_check_backoffice("reviewer")
        self.write({"state": "unpublished"})
        return True

    def action_rebuild(self):
        self._leaders_check_backoffice("reviewer")
        for rec in self:
            if rec.state != "draft":
                raise UserError(_("Only a draft can be rebuilt."))
            self._build_for(rec.week_start)
        return True

    @api.model
    def action_build_now(self):
        """The menu item: build the draft of this week."""
        self._leaders_check_backoffice("reviewer") if not self.env.su else None
        record = self._build_for(self._this_monday())
        return {"type": "ir.actions.act_window", "res_model": self._name, "res_id": record.id, "view_mode": "form"}

    @api.model
    def _this_monday(self):
        today = pytz.utc.localize(fields.Datetime.now()).astimezone(CAIRO).date()
        return today - timedelta(days=today.weekday())

    @api.model
    def _cron_build_weekly(self):
        """Every Monday: the draft of the eight full weeks before it (nothing is published without a person)."""
        monday = self._this_monday()
        if not self.sudo().search_count([("week_start", "=", monday)]):  # a draft a person is editing is left alone
            self._build_for(monday)

    @api.model
    def _latest_published(self):
        return self.sudo().search([("state", "=", "published")], order="published_at desc, id desc", limit=1)


class AnalyticsInsight(models.Model):
    _name = "leaders.analytics.insight"
    _description = "Market Analytics Finding"
    _order = "snapshot_id, sequence, id"

    snapshot_id = fields.Many2one("leaders.analytics.snapshot", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    tab = fields.Selection([("demand", "Demand"), ("supply", "Supply"), ("prices", "Prices"),
                            ("governorates", "Governorates")], required=True)
    value = fields.Char("Figure (Arabic)", help="Already formatted, with Latin digits: 21%, 680 ألف جنيه.")
    value_en = fields.Char("Figure (English)", help="Already formatted, with Latin digits: 21%, EGP 680K.")
    label = fields.Char("What it is (Arabic)")
    label_en = fields.Char("What it is (English)")
    body = fields.Text("Text (Arabic)")
    body_en = fields.Text("Text (English)")
