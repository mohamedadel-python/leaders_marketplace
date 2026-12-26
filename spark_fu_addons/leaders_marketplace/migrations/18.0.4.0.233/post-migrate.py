"""A vendor is on one plan at a time.

Before, a plan picked but not paid was already shown as the vendor's plan, and a different plan paid while another was
still running was queued behind it, so the vendor had two plans at once. Now:
* a different plan queued behind a running one starts today and the running one ends today (the end of the paid time
  stays what it was, so the vendor loses no paid day);
* the vendor's plan is the one of the paid period running today (the first paid one while none has started); a plan
  that was only picked and never paid is no longer shown as the vendor's plan.
"""
from odoo import SUPERUSER_ID, api, fields


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {"tracking_disable": True})
    today = fields.Date.context_today(env["res.partner"])
    cr.execute("SELECT DISTINCT vendor_id FROM leaders_subscription_order")
    for (vendor_id,) in cr.fetchall():
        cr.execute("""SELECT id, plan_id, date_start, date_end FROM leaders_subscription_order
                       WHERE vendor_id = %s AND state = 'paid' AND date_start IS NOT NULL
                       ORDER BY date_start, id""", (vendor_id,))
        paid = [dict(zip(("id", "plan", "start", "end"), row)) for row in cr.fetchall()]
        prev = None
        for cur in paid:
            if prev and cur["plan"] != prev["plan"] and cur["start"] > today and prev["end"] > today:
                prev["start"], prev["end"] = min(prev["start"], today), today
                cur["start"] = today
                cr.execute("UPDATE leaders_subscription_order SET date_start=%s, date_end=%s WHERE id=%s",
                           (prev["start"], prev["end"], prev["id"]))
                cr.execute("UPDATE leaders_subscription_order SET date_start=%s WHERE id=%s", (cur["start"], cur["id"]))
            prev = cur
        vendor = env["res.partner"].browse(vendor_id)
        if paid:
            started = [o for o in paid if o["start"] <= today]
            plan_id = (started[-1] if started else paid[0])["plan"]
            if vendor.leaders_contract_model == "subscription" and vendor.leaders_subscription_plan_id.id != plan_id:
                vendor.leaders_subscription_plan_id = plan_id
        else:
            cr.execute("SELECT 1 FROM leaders_subscription_order WHERE vendor_id=%s AND state='pending' AND plan_id=%s",
                       (vendor_id, vendor.leaders_subscription_plan_id.id or 0))
            if cr.fetchone():  # the plan was only asked for, never paid
                vendor.leaders_subscription_plan_id = False
