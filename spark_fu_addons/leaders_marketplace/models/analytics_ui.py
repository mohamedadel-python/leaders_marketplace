"""The look of the analytics report inside Odoo: a small dashboard, not an Odoo form.

Every kind of number is drawn the way it is read: a share of one whole as a ring, a ranking as bars, time as columns
or a calendar of cells, prices (which run over orders of magnitude) on a log scale, the rest as short tables. Every mark
tells what it is when the pointer rests on it. Plain HTML and SVG with one scoped style block, so it needs nothing from
Odoo and looks the same in either language (the text follows the language, the charts keep their time left to right).
"""
import math

from markupsafe import Markup, escape

INK, INK2, LINE, SURFACE, PAGE = "#191919", "#666666", "#e6e8ec", "#ffffff", "#f6f7f9"
CAT = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17")  # the validated categorical order
RAMP = ("#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#1b64be", "#0e3d7e")  # one hue, light to dark
OTHER = "#9ca3af"

CSS = """<style>
.lma{--ink:%(ink)s;--ink2:%(ink2)s;--line:%(line)s;--card:%(card)s;--blue:%(c1)s;font-family:-apple-system,"Segoe UI",Roboto,"Noto Sans Arabic",Arial,sans-serif;color:var(--ink);line-height:1.45}
.lma *{box-sizing:border-box}
.lma .num{font-variant-numeric:tabular-nums;direction:ltr;unicode-bidi:isolate;display:inline-block}
.lma .banner{display:flex;align-items:center;gap:12px;padding:14px 18px;border-radius:12px;font-size:15px;margin-bottom:16px}
.lma .banner.ok{background:#ecfdf5;color:#065f46;border:1px solid #a7f3d0}
.lma .banner.bad{background:#fef2f2;color:#991b1b;border:1px solid #fecaca}
.lma .banner.live{background:#eff6ff;color:#1e40af;border:1px solid #bfdbfe}
.lma .banner .dot{width:10px;height:10px;border-radius:50%%;background:currentColor;flex:0 0 10px}
.lma .banner ul{margin:6px 0 0;padding-inline-start:18px}
.lma .period{color:var(--ink2);font-size:13px;margin:0 0 14px}
.lma .kpis{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr))}
.lma .kpi{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 18px;position:relative}
.lma .kpi .lbl{font-size:13px;color:var(--ink2);margin-bottom:6px}
.lma .kpi .val{font-size:34px;font-weight:700;letter-spacing:-.5px;line-height:1.1}
.lma .kpi .ctx{font-size:12px;color:var(--ink2);margin-top:6px}
.lma .kpi svg{display:block;width:100%%;height:30px;margin-top:8px}
.lma h3{font-size:18px;margin:30px 0 4px;font-weight:650}
.lma .sub{font-size:13px;color:var(--ink2);margin:0 0 12px}
.lma .card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px}
.lma .two{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));margin-top:14px}
.lma .finds{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(230px,1fr))}
.lma .find{background:var(--card);border:1px solid var(--line);border-inline-start:4px solid var(--blue);border-radius:12px;padding:14px 16px}
.lma .find .v{font-size:26px;font-weight:700;color:var(--blue);line-height:1.1}
.lma .find .l{font-size:14px;margin-top:4px}
.lma .find .b{font-size:12px;color:var(--ink2);margin-top:6px}
.lma [data-tip]{position:relative}
.lma [data-tip]:hover::after{content:attr(data-tip);position:absolute;z-index:30;bottom:calc(100%% + 8px);left:50%%;transform:translateX(-50%%);background:#191919;color:#fff;padding:6px 10px;border-radius:8px;font-size:12px;font-weight:500;white-space:nowrap;box-shadow:0 4px 14px rgba(0,0,0,.22);pointer-events:none;direction:inherit}
.lma [data-tip]:hover::before{content:"";position:absolute;z-index:30;bottom:calc(100%% + 3px);left:50%%;transform:translateX(-50%%);border:5px solid transparent;border-top-color:#191919;border-bottom:0;pointer-events:none}
.lma .heat{display:grid;gap:3px;direction:ltr;align-items:center}
.lma .heat .rowname{font-size:13px;padding-inline-end:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;direction:inherit}
.lma .cell{height:22px;border-radius:4px}
.lma .cell:hover{outline:2px solid var(--ink);outline-offset:1px;z-index:2}
.lma .none{background:repeating-linear-gradient(135deg,#f3f4f6 0 4px,#e5e7eb 4px 5px)}
.lma .axis{display:flex;direction:ltr;font-size:11px;color:var(--ink2);margin-top:4px}
.lma .legend{display:flex;flex-wrap:wrap;gap:14px;font-size:12px;color:var(--ink2);margin-top:10px;align-items:center}
.lma .legend i{display:inline-block;width:12px;height:12px;border-radius:3px;vertical-align:-2px;margin-inline-end:6px}
.lma .ring{display:flex;gap:26px;align-items:center;flex-wrap:wrap}
.lma .ring .holder{position:relative;width:170px;height:170px;flex:0 0 170px;direction:ltr}
.lma .ring .holder .mid{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;pointer-events:none}
.lma .ring .holder .mid b{font-size:26px;line-height:1.1}
.lma .ring .holder .mid span{font-size:12px;color:var(--ink2)}
.lma .slice{transition:stroke-width .12s;cursor:default}
.lma .slice:hover{stroke-width:7.5}
.lma .keys{list-style:none;margin:0;padding:0;flex:1;min-width:210px}
.lma .keys li{display:flex;align-items:center;gap:10px;padding:5px 0;font-size:14px;border-bottom:1px solid #f1f2f4}
.lma .keys li:last-child{border-bottom:0}
.lma .keys li i{width:12px;height:12px;border-radius:3px;flex:0 0 12px}
.lma .keys li span{flex:1}
.lma .keys li strong{font-variant-numeric:tabular-nums;direction:ltr}
.lma .bars .r{display:grid;grid-template-columns:minmax(90px,170px) 1fr 70px;gap:12px;align-items:center;margin:9px 0;font-size:14px}
.lma .bars .t{height:10px;background:#f0f1f3;border-radius:5px;overflow:hidden;direction:ltr}
.lma .bars .t div{height:100%%;border-radius:5px}
.lma .bars .v{text-align:end;font-weight:600;font-variant-numeric:tabular-nums;direction:ltr}
.lma .cols{display:flex;gap:6px;align-items:flex-end;direction:ltr}
.lma .cols .c{flex:1;display:flex;flex-direction:column;justify-content:flex-end;align-items:center;min-width:0}
.lma .cols .c .bar{width:100%%;border-radius:5px 5px 0 0;min-height:2px}
.lma .cols .c .bar:hover{filter:brightness(.88)}
.lma .cols .c .cap{font-size:11px;color:var(--ink2);margin-top:5px;height:14px;white-space:nowrap}
.lma .cols .c .top{font-size:11px;color:var(--ink);height:15px}
.lma .seg{display:flex;height:46px;border-radius:10px;overflow:hidden;gap:2px;direction:ltr}
.lma .seg div{display:flex;align-items:center;justify-content:center;color:#fff;font-size:13px;font-weight:600;min-width:0}
.lma .seg div:hover{filter:brightness(.9)}
.lma table.t{width:100%%;border-collapse:collapse;font-size:14px}
.lma table.t th{text-align:start;font-size:12px;color:var(--ink2);font-weight:600;padding:8px 10px;border-bottom:1px solid var(--line)}
.lma table.t td{padding:9px 10px;border-bottom:1px solid #f1f2f4}
.lma table.t td.n{font-variant-numeric:tabular-nums;direction:ltr;text-align:end}
.lma .rng{display:grid;grid-template-columns:minmax(90px,150px) 1fr 110px;gap:12px;align-items:center;margin:7px 0;font-size:14px}
.lma .rng .m{text-align:end;font-weight:600;font-variant-numeric:tabular-nums;direction:ltr}
.lma .rng svg{width:100%%;height:26px;display:block}
.lma .note{margin-top:14px;padding:10px 14px;background:#fffbeb;border:1px solid #fde68a;border-radius:10px;font-size:13px;color:#92400e}
</style>""" % {"ink": INK, "ink2": INK2, "line": LINE, "card": SURFACE, "c1": CAT[0]}


def _n(value):
    """A number as the page shows it: thousands separators, Latin digits."""
    if isinstance(value, float) and value != int(value):
        return "{:,.1f}".format(value)
    return "{:,}".format(int(value))


class Dashboard:
    def __init__(self, data, ar, window, state, insights, problems):
        self.d, self.ar, self.window, self.state = data, ar, window, state
        self.insights, self.problems = insights, problems

    # ------------------------------------------------------------------ helpers
    def T(self, a, e):
        return a if self.ar else e

    def name(self, pair):
        return escape(pair["ar" if self.ar else "en"])

    def root(self, inner):
        return Markup('<div class="lma" dir="%s">%s%s</div>') % ("rtl" if self.ar else "ltr", Markup(CSS), inner)

    @staticmethod
    def tip(text):
        return escape(text)

    # ------------------------------------------------------------------ pieces
    def sparkline(self, values, colour):
        if not values or not any(values):
            return Markup("")
        top = max(values) or 1
        step = 100.0 / max(len(values) - 1, 1)
        pts = " ".join("%.2f,%.2f" % (n * step, 26 - 24.0 * v / top) for n, v in enumerate(values))
        return Markup('<svg viewBox="0 0 100 28" preserveAspectRatio="none" aria-hidden="true">'
                      '<polygon points="0,28 %s 100,28" fill="%s" opacity=".14"/>'
                      '<polyline points="%s" fill="none" stroke="%s" stroke-width="1.8" vector-effect="non-scaling-stroke"/></svg>'
                      ) % (pts, colour, pts, colour)

    def ring(self, rows, centre, as_share, hint):
        """Parts of one whole as a ring (<= 6 slices; the tail folds into "Other")."""
        rows = [(lab, v) for lab, v in rows if v]
        if len(rows) > 6:
            rest = sum(v for _l, v in rows[5:])
            rows = rows[:5] + [(self.T("أخرى", "Other"), rest)]
        total = sum(v for _l, v in rows)
        whole = 1.0 if as_share else float(total or 1)
        if whole - total > 0.006 * whole:
            rows.append((self.T("أخرى", "Other"), whole - total))
        slices, keys, offset = [], [], 0.0
        for n, (lab, v) in enumerate(rows):
            colour = OTHER if lab == self.T("أخرى", "Other") else CAT[n % len(CAT)]
            share = 100.0 * v / whole
            text = "%s: %s%%" % (lab, round(share)) if as_share else "%s: %s (%s%%)" % (lab, _n(v), round(share))
            slices.append(Markup('<circle class="slice" cx="21" cy="21" r="15.9155" fill="none" stroke="%s" stroke-width="5.5" '
                                 'stroke-dasharray="%.3f %.3f" stroke-dashoffset="%.3f"><title>%s</title></circle>')
                          % (colour, max(share - 0.7, 0.1), 100 - max(share - 0.7, 0.1), 25 - offset, text))
            offset += share
            keys.append(Markup('<li data-tip="%s"><i style="background:%s"></i><span>%s</span><strong>%s</strong></li>')
                        % (self.tip(text), colour, lab, ("%s%%" % round(share)) if as_share
                           else Markup("%s <small style='color:%s;font-weight:400'>%s%%</small>") % (_n(v), INK2, round(share))))
        return Markup(
            '<div class="ring"><div class="holder"><svg viewBox="0 0 42 42" width="170" height="170"><circle cx="21" cy="21" r="15.9155" '
            'fill="none" stroke="#f0f1f3" stroke-width="5.5"/>%s</svg><div class="mid"><b class="num">%s</b><span>%s</span></div></div>'
            '<ul class="keys">%s</ul></div>') % (Markup("").join(slices), centre[0], centre[1], Markup("").join(keys))

    def ranked(self, rows, colour=CAT[0], fmt=None):
        """A ranking: one bar for each item, largest first, against the largest."""
        top = max((v for _l, v in rows), default=0) or 1
        out = []
        for lab, v in rows:
            shown = fmt(v) if fmt else _n(v)
            out.append(Markup('<div class="r" data-tip="%s"><div>%s</div><div class="t"><div style="width:%.1f%%;background:%s"></div></div>'
                              '<div class="v">%s</div></div>') % (self.tip("%s: %s" % (lab, shown)), lab, max(2.0, 100.0 * v / top), colour, shown))
        return Markup('<div class="bars">%s</div>') % Markup("").join(out)

    def columns(self, values, captions, tips, shown, height, accent_peak=True):
        """Time (or any ordered scale) as columns; the highest is the accent, the rest recede."""
        top = max(values) or 1
        peak = values.index(max(values)) if values and max(values) else -1
        cols = Markup("").join(
            Markup('<div class="c" data-tip="%s"><div class="top">%s</div><div class="bar" style="height:%dpx;background:%s"></div>'
                   '<div class="cap">%s</div></div>')
            % (self.tip(tips[n]), _n(v) if shown and v else "", max(2, round(height * v / top)) if v else 2,
               (RAMP[4] if (accent_peak and n == peak) else RAMP[1]) if v else "#eceef1", captions[n])
            for n, v in enumerate(values))
        return Markup('<div class="cols" style="height:%dpx;align-items:flex-end">%s</div>') % (height + 36, cols)

    def heat(self, daily):
        """A calendar of cells: one row for each source, one cell for each day, darker means more."""
        days = daily["days"]
        rows = []
        template = "minmax(120px,170px) " + " ".join(["minmax(7px,1fr)"] * len(days))
        for g in daily["groups"]:
            cells = [c for c in g["cells"] if isinstance(c, int)]
            top = max(cells) if cells else 0
            row = [Markup('<div class="rowname" title="%s">%s</div>') % (self.name(g["name"]), self.name(g["name"]))]
            for day, c in zip(days, g["cells"]):
                if c is None:
                    row.append(Markup('<div class="cell none" data-tip="%s"></div>')
                               % self.tip("%s — %s: %s" % (g["name"]["ar" if self.ar else "en"], day, self.T("لم يبدأ المصدر بعد", "the source had not started"))))
                else:
                    level = 0 if not c else min(5, int(6.0 * c / top) if top else 0)
                    colour = "#eef0f3" if not c else RAMP[level]
                    row.append(Markup('<div class="cell" style="background:%s" data-tip="%s"></div>')
                               % (colour, self.tip("%s — %s: %s" % (g["name"]["ar" if self.ar else "en"], day, _n(c)))))
            rows.append(Markup("").join(row))
        marks = [Markup('<span style="flex:1;position:relative;height:14px"><span style="position:absolute;left:0;white-space:nowrap">%s</span></span>')
                 % (day[5:] if n % 7 == 0 else "") for n, day in enumerate(days)]
        legend = Markup('<div class="legend"><span>%s</span>%s<span>%s</span><span style="margin-inline-start:14px"><i style="background:#eef0f3"></i>%s</span>'
                        '<span><i class="none" style="background:repeating-linear-gradient(135deg,#f3f4f6 0 4px,#e5e7eb 4px 5px)"></i>%s</span></div>') % (
            self.T("أقل", "Less"), Markup("").join(Markup('<i style="background:%s;margin:0"></i>') % c for c in RAMP), self.T("أكثر", "More"),
            self.T("صفر", "None"), self.T("المصدر لم يبدأ بعد", "Source not started"))
        return Markup('<div class="heat" style="grid-template-columns:%s">%s</div><div class="axis" style="margin-inline-start:180px">%s</div>%s') % (
            template, Markup("").join(rows), Markup("").join(marks), legend)

    def price_ranges(self, rows):
        """What sellers ask: the usual range (25th to 75th percentile) and the median, on a log scale because prices of
        different machines differ by orders of magnitude."""
        rows = sorted(rows, key=lambda r: -r["median"])
        lo = math.log10(max(min(r["low"] for r in rows), 1) / 1.5)
        hi = math.log10(max(r["high"] for r in rows) * 1.4)
        span = hi - lo or 1

        def x(v):
            return 600.0 * (math.log10(max(v, 1)) - lo) / span
        ticks = [10 ** p for p in range(int(math.floor(lo)), int(math.ceil(hi)) + 1)]
        grid = "".join('<line x1="%.1f" y1="0" x2="%.1f" y2="26" stroke="%s" stroke-width="1"/>' % (x(t), x(t), LINE) for t in ticks if 0 <= x(t) <= 600)
        out = []
        for r in rows:
            tip = "%s — %s %s · %s %s · %s %s" % (r["label"]["ar" if self.ar else "en"], self.T("الوسيط", "median"), _n(r["median"]),
                                                  self.T("المعتاد من", "usual from"), _n(r["low"]), self.T("إلى", "to"), _n(r["high"]))
            out.append(Markup('<div class="rng" data-tip="%s"><div>%s</div><svg viewBox="0 0 600 26" preserveAspectRatio="none">%s'
                              '<rect x="%.1f" y="9" width="%.1f" height="8" rx="4" fill="%s"/><circle cx="%.1f" cy="13" r="6.5" fill="%s" stroke="#fff" stroke-width="2"/></svg>'
                              '<div class="m">%s</div></div>')
                       % (self.tip(tip), self.name(r["label"]), Markup(grid), x(r["low"]), max(x(r["high"]) - x(r["low"]), 3), RAMP[2],
                          x(r["median"]), RAMP[5], _n(r["median"])))
        scale = Markup("").join(Markup('<span style="position:absolute;left:%.1f%%;transform:translateX(-50%%)">%s</span>')
                                % (100 * x(t) / 600.0, self._short(t)) for t in ticks if 0 <= x(t) <= 600)
        axis = Markup('<div class="rng" style="margin-top:2px"><div></div>'
                      '<div style="position:relative;height:16px;font-size:11px;color:%s;direction:ltr">%s</div><div></div></div>') % (INK2, scale)
        legend = Markup('<div class="legend"><span><i style="background:%s;height:8px;margin-top:2px"></i>%s</span><span><i style="background:%s;border-radius:50%%"></i>%s</span>'
                        '<span>%s</span></div>') % (RAMP[2], self.T("النطاق المعتاد (من الربع الأول للثالث)", "The usual range (25th to 75th percentile)"),
                                                   RAMP[5], self.T("الوسيط (جنيه)", "Median (EGP)"),
                                                   self.T("المقياس لوغاريتمي: كل خطوة تساوي عشرة أضعاف", "Log scale: each step is ten times the one before"))
        return Markup('<div>%s%s%s</div>') % (Markup("").join(out), axis, legend)

    @staticmethod
    def _short(v):
        return "%gM" % (v / 1e6) if v >= 1e6 else ("%gK" % (v / 1e3) if v >= 1e3 else "%g" % v)

    # ------------------------------------------------------------------ the two pages
    def head(self):
        d, T = self.d, self.T
        if self.problems:
            banner = Markup('<div class="banner bad"><span class="dot"></span><div><strong>%s</strong><ul>%s</ul></div></div>') % (
                T("التقرير غير جاهز للنشر:", "The report is not ready to publish:"),
                Markup("").join(Markup("<li>%s: %s</li>") % (f, w) for f, w in self.problems[:6]))
        elif self.state == "published":
            banner = Markup('<div class="banner live"><span class="dot"></span><strong>%s</strong></div>') % T(
                "هذا التقرير منشور على الموقع.", "This report is live on the website.")
        else:
            banner = Markup('<div class="banner ok"><span class="dot"></span><div><strong>%s</strong> %s</div></div>') % (
                T("جاهز للنشر.", "Ready to publish."), T("اقرأ الأرقام والنتائج ثم اضغط انشر.", "Read the figures and the findings, then press Publish."))
        daily = d["daily"]
        started = next((n for n, v in enumerate(daily["totals"]) if v), None)
        by_name = {g["name"]["en"]: g["cells"] for g in daily["groups"]}
        series = [daily["totals"][started:] if started is not None else [], [], [],
                  [c or 0 for c in by_name.get("Customer requests", [])][started or 0:],
                  [c or 0 for c in by_name.get("Store searches", [])][started or 0:], daily["totals"][started:] if started is not None else []]
        labels = ((self.T("عملية اتحلّلت", "records analysed"), self.T("كل ما اتحلّل في الفترة", "Everything counted in the period")),
                  (self.T("معدة منشورة", "equipment listed"), self.T("منشورة الآن على المتجر", "Listed on the shop now")),
                  (self.T("بايع", "sellers"), self.T("عندهم معدات منشورة", "With equipment listed")),
                  (self.T("طلب", "requests"), self.T("شراء أو إيجار أو عرض سعر", "Buy, rent or quote")),
                  (self.T("عملية بحث", "searches"), self.T("بحث الزوار في المتجر", "Visitors searching the shop")),
                  (self.T("عملية يومياً", "records a day"), self.T("المتوسط في الفترة", "Average over the period")))
        kpis = Markup("").join(
            Markup('<div class="kpi" data-tip="%s"><div class="lbl">%s</div><div class="val num">%s</div><div class="ctx">%s</div>%s</div>')
            % (self.tip(labels[n][1]), labels[n][0], _n(value), labels[n][1], self.sparkline(series[n], CAT[0]))
            for n, value in enumerate(d["stats"]))
        note = Markup("")
        if started:
            note = Markup('<div class="note">%s</div>') % T("ملاحظة: البيانات بدأت في %s، فالأسابيع الأولى فاضية." % daily["days"][started],
                                                          "Note: the data starts on %s, so the first weeks are empty." % daily["days"][started])
        finds = Markup("").join(
            Markup('<div class="find"><div class="v num">%s</div><div class="l">%s</div><div class="b">%s</div></div>')
            % (escape(f.value if self.ar else f.value_en or ""), escape(f.label if self.ar else f.label_en or ""),
               escape(f.body if self.ar else f.body_en or "")) for f in self.insights)
        return self.root(Markup(
            '%s<p class="period">%s</p><div class="kpis">%s</div>%s<h3>%s</h3><p class="sub">%s</p><div class="finds">%s</div>'
            '<p class="sub" style="margin-top:18px">%s</p>') % (
            banner, T("الفترة: من %s إلى %s. كل الأرقام من بيانات سبارك فو نفسها." % self.window, "Period: %s to %s. All the numbers are Spark Fu's own data." % self.window),
            kpis, note, T("ماذا يقول التقرير", "What the report says"), T("هذه النتائج هي نفسها اللي بتظهر على الموقع.", "These findings are what the website shows."),
            finds, T("كل الأرقام بالرسوم في تبويب «كل الأرقام».", "Every number, with its chart, is in the «Full numbers» tab.")))

    def details(self):
        d, T = self.d, self.T
        daily, parts = d["daily"], []

        def section(title, hint, body):
            return Markup('<h3>%s</h3><p class="sub">%s</p><div class="card">%s</div>') % (title, hint, body)
        parts.append(section(T("النشاط يوم بيوم", "Activity day by day"),
                             T("كل خلية يوم وكل صف مصدر. مرّر على الخلية لترى الرقم. لكل صف مقياسه، فلا تُقارن بين الصفوف.",
                               "Each cell is a day, each row a source. Rest on a cell to read it. Each row has its own scale, so rows are not compared."),
                             self.heat(daily)))
        highlights = {c["title"]["en"]: c for c in d["highlights"]}
        supply = next((c for c in d["highlights"] if c["tab"] == "supply" and c["unit"] == "share"), None) if d["highlights"] else None
        condition = next((c for c in d["highlights"] if c["tab"] == "supply" and c.get("unit") == "count"), None)
        left, right = Markup(""), Markup("")
        if supply:
            rows = [(self.name(r["label"]), r["value"]) for r in supply["rows"]]
            left = Markup('<div class="card"><h3 style="margin-top:0">%s</h3><p class="sub">%s</p>%s</div>') % (
                self.name(supply["title"]), self.name(supply["subtitle"]), self.ring(rows, (_n(d["stats"][1]), T("معدة منشورة", "listed")), True, ""))
        if condition:
            total = sum(r["value"] for r in condition["rows"]) or 1
            segs = Markup("").join(
                Markup('<div data-tip="%s" style="width:%.2f%%;background:%s">%s</div>')
                % (self.tip("%s: %s (%s%%)" % (r["label"]["ar" if self.ar else "en"], _n(r["value"]), round(100.0 * r["value"] / total))),
                   100.0 * r["value"] / total, (CAT[0], CAT[2], CAT[3])[n % 3],
                   ("%s%%" % round(100.0 * r["value"] / total)) if r["value"] / total > 0.1 else "")
                for n, r in enumerate(condition["rows"]))
            legend = Markup('<div class="legend">%s</div>') % Markup("").join(
                Markup('<span><i style="background:%s"></i>%s — <b class="num">%s</b></span>') % ((CAT[0], CAT[2], CAT[3])[n % 3], self.name(r["label"]), _n(r["value"]))
                for n, r in enumerate(condition["rows"]))
            right = Markup('<div class="card"><h3 style="margin-top:0">%s</h3><p class="sub">%s</p><div class="seg">%s</div>%s</div>') % (
                self.name(condition["title"]), self.name(condition["subtitle"]), segs, legend)
        if left or right:
            parts.append(Markup('<div class="two">%s%s</div>') % (left, right))
        ranges = next((c for c in d["highlights"] if c["kind"] == "ranges"), None)
        if ranges and ranges["rows"]:
            parts.append(section(self.name(ranges["title"]), self.name(ranges["subtitle"]), self.price_ranges(ranges["rows"])))
        demand = next((c for c in d["highlights"] if c["tab"] == "demand"), None)
        gov = next((c for c in d["highlights"] if c["tab"] == "governorates"), None)
        left, right = Markup(""), Markup("")
        if demand:
            left = Markup('<div class="card"><h3 style="margin-top:0">%s</h3><p class="sub">%s</p>%s</div>') % (
                self.name(demand["title"]), self.name(demand["subtitle"]),
                self.ranked([(self.name(r["label"]), r["value"]) for r in demand["rows"]], CAT[1]))
        if gov:
            rows = [(self.name(r["label"]), r["value"]) for r in gov["rows"]]
            body = self.ring(rows, (_n(len(rows)), T("محافظات", "governorates")), True, "") if len(rows) <= 6 else \
                self.ranked(rows, CAT[2], lambda v: "%s%%" % round(v * 100))
            right = Markup('<div class="card"><h3 style="margin-top:0">%s</h3><p class="sub">%s</p>%s</div>') % (
                self.name(gov["title"]), self.name(gov["subtitle"]), body)
        if left or right:
            parts.append(Markup('<div class="two">%s%s</div>') % (left, right))
        pulse = d["pulse"]
        days_v = pulse["weekdays"]
        busiest = max(days_v, key=lambda w: w["value"]) if days_v else None
        weekday = self.columns([w["value"] for w in days_v], [self.name(w["label"]) for w in days_v],
                               ["%s: %s" % (w["label"]["ar" if self.ar else "en"], _n(w["value"])) for w in days_v], True, 120)
        hours = self.columns(pulse["hours"], [("%02d" % h) if h % 3 == 0 else "" for h in range(24)],
                             ["%02d:00 — %s" % (h, _n(v)) for h, v in enumerate(pulse["hours"])], False, 120)
        parts.append(Markup('<h3>%s</h3><p class="sub">%s</p><div class="two" style="margin-top:0"><div class="card"><div class="sub">%s</div>%s</div>'
                            '<div class="card"><div class="sub">%s</div>%s</div></div>') % (
            T("متى يكون النشاط", "When the activity happens"),
            T("بتوقيت القاهرة. الأعلى بلون أغمق.%s" % ((" الأكثر نشاطاً: %s." % busiest["label"]["ar"]) if busiest and busiest["value"] else ""),
              "Cairo time. The highest is the darker column.%s" % ((" Busiest: %s." % busiest["label"]["en"]) if busiest and busiest["value"] else "")),
            T("أيام الأسبوع", "Days of the week"), weekday, T("ساعات اليوم", "Hours of the day"), hours))
        weeks = [w for w in d["weeks"] if w["posts"]]
        if weeks:
            top = max(max(w["offers"], w["requests"]) for w in weeks) or 1
            cols = Markup("").join(
                Markup('<div class="c" style="flex:1"><div style="display:flex;gap:6px;align-items:flex-end;height:130px;justify-content:center">'
                       '<div class="c" style="width:34px" data-tip="%s"><div class="top">%s</div><div class="bar" style="height:%dpx;background:%s"></div></div>'
                       '<div class="c" style="width:34px" data-tip="%s"><div class="top">%s</div><div class="bar" style="height:%dpx;background:%s"></div></div></div>'
                       '<div class="cap">%s</div></div>')
                % (self.tip("%s — %s: %s" % (w["weekStart"], T("معروض", "offered"), _n(w["offers"]))), _n(w["offers"]) if w["offers"] else "",
                   max(2, round(110.0 * w["offers"] / top)), CAT[0],
                   self.tip("%s — %s: %s" % (w["weekStart"], T("مطلوب", "requested"), _n(w["requests"]))), _n(w["requests"]) if w["requests"] else "",
                   max(2, round(110.0 * w["requests"] / top)), CAT[1], w["weekStart"]) for w in weeks)
            legend = Markup('<div class="legend"><span><i style="background:%s"></i>%s</span><span><i style="background:%s"></i>%s</span></div>') % (
                CAT[0], T("معروض (إعلانات جديدة)", "Offered (new listings)"), CAT[1], T("مطلوب (طلبات العملاء)", "Requested (customer requests)"))
            parts.append(section(T("أسبوعاً بأسبوع", "Week by week"),
                                 T("المعروض مقابل المطلوب في كل أسبوع.", "What was offered against what was requested, each week."),
                                 Markup('<div class="cols" style="align-items:flex-end">%s</div>%s') % (cols, legend)))
        rows = Markup("").join(Markup("<tr><td>%s</td><td class='n'>%s</td><td class='n'>%s</td><td class='n'>%s</td></tr>")
                               % (self.name(g["name"]), _n(g["postsRead"]), g["from"], g["to"]) for g in d["groups"])
        parts.append(section(T("من أين جاءت الأرقام", "Where the numbers come from"),
                             T("هذه أنواع مختلفة من العمليات، فلا تُقارن ببعضها.", "These are different kinds of records, so they are not compared with each other."),
                             Markup('<table class="t"><thead><tr><th>%s</th><th>%s</th><th>%s</th><th>%s</th></tr></thead><tbody>%s</tbody></table>') % (
                                 T("المصدر", "Source"), T("العمليات", "Records"), T("أول يوم", "First day"), T("آخر يوم", "Last day"), rows)))
        return self.root(Markup("").join(parts))
