"""The market analytics report: ``GET /analytics/snapshot`` returns the newest published snapshot in one read."""
from odoo import http
from odoo.http import request

from ..tools.auth_errors import AuthApiError, json_response
from .storefront_common import rate_limit, storefront_api


class StorefrontAnalytics(http.Controller):

    @http.route("/analytics/snapshot", type="http", auth="public", methods=["GET", "OPTIONS"], csrf=False,
                save_session=False)
    @storefront_api(["GET"])
    def snapshot(self, cors, **kw):
        """The language is ``ar`` or ``en``; a missing or unknown ``Accept-Language`` gets ``ar``. A draft is never
        returned; with nothing published the answer is ``404 not_found`` (JSON, with the CORS headers)."""
        rate_limit("sf_catalog")
        wanted = (request.httprequest.headers.get("Accept-Language") or "").strip().lower()
        lang = "en" if wanted.startswith("en") else "ar"
        record = request.env["leaders.analytics.snapshot"]._latest_published()
        if not record:
            raise AuthApiError(404, "not_found", "No analytics snapshot has been published yet.")
        return json_response(record._render(lang), 200, cors)
