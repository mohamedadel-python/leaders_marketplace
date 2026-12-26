"""A category a vendor introduced from a sheet waits for the marketplace team: approve it, or merge it into the
category it really is (the vendor wrote the name a little differently)."""
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ProductPublicCategoryReview(models.Model):
    _inherit = "product.public.category"

    leaders_pending_review = fields.Boolean(
        "Waiting for review", index=True, copy=False,
        help="A vendor's sheet introduced this category. It stays hidden from the storefront until the team approves it "
             "or merges it into an existing category.")

    def action_leaders_approve(self):
        """The category is right as it is: it joins the storefront."""
        self.write({"leaders_pending_review": False, "leaders_hidden": False})
        return True

    def action_leaders_merge(self):
        return {
            "type": "ir.actions.act_window", "res_model": "leaders.category.merge.wizard", "view_mode": "form",
            "target": "new", "context": {"default_source_id": self.id},
        }


class CategoryMergeWizard(models.TransientModel):
    _name = "leaders.category.merge.wizard"
    _description = "Merge a category into another"

    source_id = fields.Many2one("product.public.category", string="Category to merge", required=True, ondelete="cascade")
    target_id = fields.Many2one("product.public.category", string="Merge into", required=True,
                                domain="[('id', '!=', source_id), ('parent_id', '!=', False), ('leaders_pending_review', '=', False)]",
                                help="Its products move to this category and the category above disappears.")
    product_count = fields.Integer(compute="_compute_product_count")

    @api.depends("source_id")
    def _compute_product_count(self):
        Template = self.env["product.template"].sudo().with_context(active_test=False)
        for wizard in self:
            wizard.product_count = Template.search_count([("public_categ_ids", "in", wizard.source_id.ids)])

    def action_merge(self):
        self.ensure_one()
        source, target = self.source_id.sudo(), self.target_id.sudo()
        if source == target:
            raise UserError(_("Choose another category to merge into."))
        if source._leaders_effective().leaders_field_set != target._leaders_effective().leaders_field_set \
                or target._leaders_effective().leaders_is_service:
            raise UserError(_("A category of equipment can only be merged into a category of equipment, and a spare part category into a spare part category."))
        if source.child_id:
            raise UserError(_("This category has sub-categories; move them first."))
        templates = self.env["product.template"].sudo().with_context(active_test=False).search(
            [("public_categ_ids", "in", source.ids)])
        for template in templates:
            template.public_categ_ids = [(3, source.id), (4, target.id)]
        source.unlink()
        return {"type": "ir.actions.act_window_close"}
