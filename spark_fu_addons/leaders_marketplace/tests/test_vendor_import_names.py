"""A vendor who writes a name a little differently must not create a wrong record, and a really new category is still welcome."""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.name_match import closest, fold
from .test_catalog_spec import FETCH, IMGS, PNG, TestCatalogSpec


@tagged("post_install", "-at_install")
class TestNameMatching(TestCatalogSpec):
    locals().update({name: None for name in dir(TestCatalogSpec) if name.startswith("test_")})

    def test_the_same_name_written_differently_has_the_same_key(self):
        for a, b in (("مولدات كهربائيه", "مولدات  كهربائية"), ("أوريجنال", "اوريجنال"), ("P110 5", "p110-5"),
                     ("قِطَع غيار", "قطع غيار"), ("مولّد ١٠٠", "مولد 100")):
            self.assertEqual(fold(a), fold(b), (a, b))
        self.assertNotEqual(fold("فلتر زيت"), fold("فلتر هواء"))

    def test_only_a_close_name_is_suggested(self):
        names = ["مولدات كهربائية", "قطع غيار", "Atlas"]
        self.assertEqual(closest("مولدات", names), ["مولدات كهربائية"])
        self.assertEqual(closest("Atlass", names), ["Atlas"])
        self.assertEqual(closest("ضواغط هواء", names), [])


@tagged("post_install", "-at_install")
class TestWrongNamesInASheet(TestCatalogSpec):
    locals().update({name: None for name in dir(TestCatalogSpec) if name.startswith("test_")})

    def setUp(self):
        super().setUp()
        self.Categ = self.env["product.public.category"]
        self.env["ir.config_parameter"].sudo().set_param("leaders_marketplace.vendor_import_new_categories", "True")

    def _sheet(self, kind="eq_new_sale", **kw):
        content = self.env["leaders.vendor.import"]._leaders_build_template(kind, "csv")[0]
        headers = content.decode("utf-8-sig").splitlines()[0].split(",")
        values = {"name": "Names Generator", "category": "مولدات كهربائية", "brand": "Perkins", "model": "P110-5",
                  "origin": "أوريجنال", "capacity": "100", "capacity_unit": "KVA", "warranty_months": "12",
                  "price": "850000", "image_urls": IMGS, "description": "وصف"}
        values.update(kw)
        return headers, [values.get(header, "") for header in headers]

    def _check(self, kind="eq_new_sale", **kw):
        headers, row = self._sheet(kind, **kw)
        return self._job(headers, [row], kind=kind)

    def _apply_warned(self, kind, headers, rows):
        """Like _apply, for rows that carry warnings (a warning does not stop a row)."""
        job = self._job(headers, rows, kind=kind)
        self.assertFalse([e for e in self._errors(job) if e[2] == "error"], self._errors(job))
        with patch(FETCH, return_value=PNG):
            self._run(job)
        return job

    def _problems(self, job, column, level="error"):
        return [m for _r, c, lv, m in job._leaders_error_rows() if c == column and lv == level]

    def test_a_category_with_another_spelling_is_the_existing_category(self):
        before = self.Categ.search_count([])
        job = self._check(category="مولدات  كهربائيه")
        self.assertEqual(job.invalid_rows, 0, job._leaders_error_rows())
        self.assertEqual(self.Categ.search_count([]), before)
        headers, row = self._sheet(name="Spelled", model="SP-1", category="مولدات  كهربائيه")
        applied = self._apply("eq_new_sale", headers, [row])
        self.assertEqual(applied.line_ids.offer_id.product_tmpl_id.public_categ_ids.name, "مولدات كهربائية")
        self.assertEqual(self.Categ.search_count([]), before)

    def test_a_near_miss_is_refused_with_the_name_it_may_mean(self):
        before = self.Categ.search_count([])
        job = self._check(category="مولدات")
        self.assertEqual(job.invalid_rows, 1)
        message = self._problems(job, "category")[0]
        self.assertIn("Did you mean", message)
        self.assertIn("مولدات كهربائية", message)
        self.assertEqual(self.Categ.search_count([]), before)

    def test_a_really_new_category_is_allowed_and_waits_for_review(self):
        job = self._check(category="ضواغط هواء صناعية")
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 0))
        self.assertTrue(self._problems(job, "category", "warning"))
        self.assertFalse(self.Categ.search([("name", "=", "ضواغط هواء صناعية")]), "nothing is created before the vendor confirms")
        headers, row = self._sheet(category="ضواغط هواء صناعية", name="Compressor", model="CP-1")
        _h, row2 = self._sheet(category="ضواغط  هواء صناعيه", name="Compressor 2", model="CP-2")
        applied = self._apply_warned("eq_new_sale", headers, [row, row2])
        new = self.Categ.search([("name", "=", "ضواغط هواء صناعية")])
        self.assertEqual(len(new), 1, "both rows share the one category")
        self.assertTrue(new.leaders_pending_review and new.leaders_hidden)
        self.assertEqual(new.parent_id, self.env.ref("leaders_marketplace.leaders_categ_equipment"))
        self.assertEqual(new._leaders_effective().leaders_field_set, "equipment")
        self.assertEqual(applied.line_ids.offer_id.product_tmpl_id.public_categ_ids, new)

    def test_a_plus_sign_says_that_a_close_name_is_really_new(self):
        job = self._check(category="+مولدات")
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 0), job._leaders_error_rows())

    def test_the_team_can_switch_new_categories_off(self):
        self.env["ir.config_parameter"].sudo().set_param("leaders_marketplace.vendor_import_new_categories", "False")
        job = self._check(category="ضواغط هواء صناعية")
        self.assertEqual(job.invalid_rows, 1)

    def test_the_unified_sheet_cannot_create_a_category(self):
        content = self.env["leaders.vendor.import"]._leaders_build_template("products", "csv")[0]
        headers = content.decode("utf-8-sig").splitlines()[0].split(",")
        row = ["" for _h in headers]
        row[headers.index("category")] = "ضواغط هواء صناعية"
        job = self._job(headers, [row], kind="products")
        self.assertTrue(any("does not exist" in m for m in self._problems(job, "category")))

    def test_a_brand_written_with_a_typo_is_not_accepted_silently(self):
        job = self._check(brand="Perkinz")
        self.assertEqual(job.invalid_rows, 1)
        self.assertIn("Did you mean: 'Perkins'", self._problems(job, "brand")[0])

    def test_a_model_close_to_a_known_one_is_a_warning_not_a_second_model(self):
        headers, row = self._sheet(name="Known", model="PERKINS 1104")
        self._apply("eq_new_sale", headers, [row])
        models = self.env["leaders.equipment.model"]
        before = models.search_count([])
        job = self._check(model="Perkins-1104")      # the same model, another spelling
        self.assertEqual(job.invalid_rows, 0)
        self.assertFalse(self._problems(job, "model", "warning"))
        job = self._check(name="Another", model="PERKNS 1104")
        self.assertEqual(job.invalid_rows, 0)
        self.assertIn("looks like the existing 'PERKINS 1104'", self._problems(job, "model", "warning")[0])
        job = self._check(name="Third", model="PERKINS 1105")   # other digits: another model, no noise
        self.assertFalse(self._problems(job, "model", "warning"))
        self.assertEqual(models.search_count([]), before, "nothing is created by a check")

    def test_a_pending_category_is_approved_or_merged(self):
        pending = self.env["leaders.vendor.import"]._leaders_create_pending_category("ضواغط هواء", "equipment")
        target = self.Categ.search([("name", "=", "مولدات كهربائية")], limit=1)
        template = self.env["product.template"].create({"name": "Under pending", "public_categ_ids": [(6, 0, pending.ids)]})
        wizard = self.env["leaders.category.merge.wizard"].create({"source_id": pending.id, "target_id": target.id})
        self.assertEqual(wizard.product_count, 1)
        wizard.action_merge()
        self.assertFalse(pending.exists())
        self.assertIn(target, template.public_categ_ids)
        wrong = self.env["leaders.vendor.import"]._leaders_create_pending_category("ضواغط ثالثة", "equipment")
        part = self.env.ref("leaders_marketplace.leaders_categ_filters")
        with self.assertRaises(UserError):   # an equipment category is not merged into a spare part category
            self.env["leaders.category.merge.wizard"].create({"source_id": wrong.id, "target_id": part.id}).action_merge()
        other = self.env["leaders.vendor.import"]._leaders_create_pending_category("ضواغط ثانية", "part")
        other.action_leaders_approve()
        self.assertEqual((other.leaders_pending_review, other.leaders_hidden), (False, False))
