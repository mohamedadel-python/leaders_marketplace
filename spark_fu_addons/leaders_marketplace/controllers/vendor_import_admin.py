from werkzeug.exceptions import NotFound

from odoo import http
from odoo.http import request


class VendorImportAdmin(http.Controller):
    """The import templates for the back office wizard (the vendor has his own route in the portal)."""

    @http.route("/leaders/admin/import/template/<any(new_products,catalog_offers,update,equipment,spare_parts,products,eq_new_sale,eq_new_rent,eq_used_sale,eq_used_rent):kind>.<any(xlsx,csv):fmt>",
                type="http", auth="user")
    def template(self, kind, fmt, **kw):
        if not request.env.user.has_group("leaders_marketplace.group_marketplace_manager"):
            raise NotFound()
        Import = request.env["leaders.vendor.import"]
        if kind not in [k[0] for k in Import._fields["kind"].selection]:
            raise NotFound()
        content, mimetype, filename = Import._leaders_build_template(kind, fmt)
        return request.make_response(content, headers=[
            ("Content-Type", mimetype),
            ("Content-Disposition", "attachment; filename=%s" % filename)])
