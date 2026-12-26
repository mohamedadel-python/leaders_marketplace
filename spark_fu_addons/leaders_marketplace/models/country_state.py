from odoo import models


class CountryState(models.Model):
    _inherit = "res.country.state"

    def _leaders_label(self):
        """The name to show: res.country.state is not translatable, so Egypt's governorates have their Arabic list."""
        self.ensure_one()
        if (self.env.lang or "").startswith("ar") and self.country_id.code == "EG":
            from ..controllers.vendor_apply import GOVERNORATES_AR
            return GOVERNORATES_AR.get(self.code) or self.name
        return self.name
