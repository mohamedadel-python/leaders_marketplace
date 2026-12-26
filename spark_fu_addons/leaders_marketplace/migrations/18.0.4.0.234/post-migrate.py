"""Subscription plans (and the subscriptions still waiting for payment) priced in a currency that is no longer active.

The plans were made with the company's currency of the day they were installed; when the company later changed its
currency they kept the old, inactive one (the vendor saw the wrong symbol and the invoice of a paid plan could not be
posted). They follow the company's currency again; the amounts are not converted."""
from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    currency = env.company.currency_id
    if not currency.active:
        return
    ctx = env["leaders.subscription.plan"].with_context(active_test=False)
    ctx.search([("currency_id.active", "=", False)]).write({"currency_id": currency.id})
    env["leaders.subscription.order"].search(
        [("state", "=", "pending"), ("currency_id.active", "=", False)]).write({"currency_id": currency.id})
