"""B2: vendor bulk import."""
import base64
import csv
import io
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.addons.leaders_marketplace.tools.safe_fetch import SafeFetchError
from odoo.tests import tagged
from odoo.tests.common import HttpCase

from .test_security_rpc import MarketplacePortalUserCommon, PORTAL_PASSWORD
from .test_vendor_split import MarketplaceVendorCommon

PARAM = "leaders_marketplace.vendor_bulk_import_enabled"
BATCH = "leaders_marketplace.vendor_import_batch_size"
FETCH = "odoo.addons.leaders_marketplace.tools.safe_fetch.safe_get"
IMAGE_PARAM = "leaders_marketplace.vendor_import_allow_image_urls"
# 1x1 PNG
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
NEW_HEADERS = ["name", "description", "category", "sku", "price", "fulfillment", "initial_qty",
               "image_url", "markets", "discount_percent", "discount_price", "discount_start", "discount_end"]


def make_csv(headers, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(headers)
    writer.writerows(rows)
    return out.getvalue().encode()


def new_row(**kw):
    row = dict.fromkeys(NEW_HEADERS, "")
    row.update(kw)
    return [row[h] for h in NEW_HEADERS]


class ImportCommon(MarketplaceVendorCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Import = cls.env["leaders.vendor.import"]
        cls.Offer = cls.env["leaders.marketplace.offer"]
        cls.param = cls.env["ir.config_parameter"].sudo()
        cls.param.set_param(PARAM, "True")
        cls.param.set_param(IMAGE_PARAM, "True")
        cls.param.set_param("leaders_marketplace.vendor_discounts_enabled", "True")
        cls.param.set_param("leaders_marketplace.catalog_offers_enabled", "True")
        cls.category = cls.env["product.public.category"].create({"name": "Import Kitchen"})
        cls.tier = cls.env["leaders.vendor.tier"].create({"name": "Imp Tier", "code": "imp-tier", "product_limit": 0})
        cls.vendor.vendor_tier_id = cls.tier
        # a published catalog product with a barcode
        cls.catalog = cls.own_product
        cls.catalog.write({"barcode": "6223001111111", "default_code": "CAT-REF-1"})
        cls.catalog.product_tmpl_id.write({"marketplace_state": "published", "is_published": True, "sale_ok": True})

    def _job(self, headers, rows, kind="new_products", filename="data.csv", submit=False, vendor=None):
        job = self.Import.create({
            "vendor_id": (vendor or self.vendor).id, "user_id": self.env.user.id, "kind": kind,
            "file": base64.b64encode(make_csv(headers, rows)), "filename": filename,
            "submit_after_import": submit})
        job.action_validate()
        return job

    def _new_job(self, rows, **kw):
        return self._job(NEW_HEADERS, rows, **kw)

    def _errors(self, job):
        return job._leaders_error_rows()

    def _run(self, job):
        job.action_confirm()
        while job.state in ("confirmed", "processing"):
            self.Import.cron_process_imports()
        return job


@tagged("post_install", "-at_install")
class TestVendorImportValidation(ImportCommon):

    def test_new_products_good_and_bad_rows_report_row_column_message(self):
        job = self._new_job([
            new_row(name="Mug", sku="IMP-1", price="9.5", category="Import Kitchen"),
            new_row(name="", sku="IMP-2", price="3"),
            new_row(name="Cup", sku="IMP-3", price="-4"),
            new_row(name="Bowl", sku="IMP-1", price="4"),
            new_row(name="Fork", sku="FBM-1", price="4"),
            new_row(name="Spoon", sku="IMP-6", price="4", category="Nope"),
            new_row(name="Knife", sku="IMP-7", price="abc"),
        ])
        self.assertEqual(job.state, "validated")
        self.assertEqual((job.total_rows, job.valid_rows, job.invalid_rows), (7, 1, 6))
        errors = {(r, c): m for r, c, lvl, m in self._errors(job) if lvl == "error"}
        self.assertIn("name", {c for (r, c) in errors if r == 3})
        self.assertIn("cannot be negative", errors[(4, "price")])
        self.assertIn("Duplicate sku", errors[(5, "sku")])
        self.assertIn("already used", errors[(6, "sku")])
        self.assertIn("does not exist", errors[(7, "category")])
        self.assertIn("must be a number", errors[(8, "price")])

    def test_error_file_is_csv_and_xlsx(self):
        job = self._new_job([new_row(name="", sku="E-1", price="1")])
        content, mime, name = job._leaders_build_error_file("csv")
        rows = list(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        self.assertEqual(rows[0], ["row", "column", "level", "message"])
        self.assertEqual(rows[1][:3], ["2", "name", "error"])
        self.assertTrue(job.error_file)
        import openpyxl
        content, mime, name = job._leaders_build_error_file("xlsx")
        ws = openpyxl.load_workbook(io.BytesIO(content)).active
        self.assertEqual([c.value for c in ws[2]][:3], [2, "name", "error"])

    def test_missing_required_column_fails_the_file(self):
        job = self._job(["name", "sku"], [["A", "X-1"]])
        self.assertEqual(job.state, "failed")
        self.assertIn("Missing column", job.log)
        self.assertEqual(len(self._errors(job)), 1)

    def test_example_row_is_skipped_and_templates_load(self):
        for kind in ("new_products", "catalog_offers", "update"):
            for fmt in ("csv", "xlsx"):
                content, mime, name = self.Import._leaders_build_template(kind, fmt)
                self.assertTrue(content)
        content, _mime, _n = self.Import._leaders_build_template("new_products", "csv")
        job = self.Import.create({"vendor_id": self.vendor.id, "kind": "new_products",
                                  "file": base64.b64encode(content), "filename": "t.csv"})
        job.action_validate()
        self.assertEqual(job.total_rows, 0)
        content, _mime, _n = self.Import._leaders_build_template("update", "xlsx")
        job = self.Import.create({"vendor_id": self.vendor.id, "kind": "update",
                                  "file": base64.b64encode(content), "filename": "t.xlsx"})
        job.action_validate()
        self.assertEqual((job.state, job.total_rows), ("validated", 0))

    def test_new_products_without_a_sku_column_get_generated_codes(self):
        headers = [h for h in NEW_HEADERS if h != "sku"]
        job = self._job(headers, [["Gen One", "", "", "5", "fbm", "", "", "", "", "", "", ""],
                                  ["Gen Two", "", "", "6", "fbm", "", "", "", "", "", "", ""]])
        self.assertEqual((job.valid_rows, job.invalid_rows), (2, 0))
        self._run(job)
        offers = self.Offer.search([("vendor_id", "=", self.vendor.id), ("product_tmpl_id.name", "in", ["Gen One", "Gen Two"])])
        self.assertEqual(len(offers), 2)
        self.assertTrue(all(offers.mapped("seller_sku")))
        self.assertEqual(len(set(offers.mapped("seller_sku"))), 2)

    def test_fbl_row_refused_when_fbl_is_off(self):
        self.param.set_param("leaders_marketplace.fbl_enabled", "False")
        job = self._new_job([new_row(name="A", sku="F-1", price="1", fulfillment="fbl"),
                             new_row(name="B", sku="F-2", price="1", fulfillment="fbm")])
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 1))
        self.assertIn("not available", self._errors(job)[0][3])

    def test_fbl_with_initial_qty_and_bad_fulfillment_refused(self):
        job = self._new_job([new_row(name="A", sku="F-1", price="1", fulfillment="fbl", initial_qty="5"),
                             new_row(name="B", sku="F-2", price="1", fulfillment="xyz"),
                             new_row(name="C", sku="F-3", price="1", fulfillment="fbl")])
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 2))

    def test_forced_policy_warns_when_stock_cannot_be_added(self):
        self.env["leaders.fulfillment.policy"].create({
            "name": "Force FBL", "vendor_id": self.vendor.id, "forced_fulfillment_type": "fbl"})
        job = self._new_job([new_row(name="A", sku="P-1", price="1", initial_qty="5")])
        self.assertEqual(job.valid_rows, 1)
        self._run(job)
        offer = self.Offer.search([("vendor_id", "=", self.vendor.id), ("seller_sku", "=", "P-1")])
        self.assertEqual(offer.fulfillment_type, "fbl")
        levels = [(lvl, c) for r, c, lvl, m in self._errors(job)]
        self.assertIn(("warning", "initial_qty"), levels)

    def test_product_limit_counts_the_rows_of_the_file(self):
        self.tier.product_limit = 4  # the vendor already has 2 offers
        job = self._new_job([new_row(name=str(i), sku="L-%s" % i, price="1") for i in range(4)])
        self.assertEqual((job.valid_rows, job.invalid_rows), (1 + 1, 2))
        self.assertIn("tier product limit", self._errors(job)[0][3])

    def test_limit_is_rechecked_at_apply(self):
        job = self._new_job([new_row(name=str(i), sku="L-%s" % i, price="1") for i in range(3)])
        self.assertEqual(job.valid_rows, 3)
        self.tier.product_limit = 3
        self._run(job)
        self.assertEqual((job.applied_rows, job.failed_rows), (1, 2))
        self.assertEqual(job.state, "done")

    def test_markets_must_be_known_and_allowed(self):
        site_a = self.env["website"].search([], limit=1)
        site_b = self.env["website"].create({"name": "Import Market B"})
        self.vendor.vendor_market_ids = site_a
        job = self._new_job([
            new_row(name="A", sku="M-1", price="1", markets=site_a.name),
            new_row(name="B", sku="M-2", price="1", markets="Import Market B"),
            new_row(name="C", sku="M-3", price="1", markets="Ghost Market")])
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 2))
        self.assertTrue(site_b)

    def test_discount_columns(self):
        job = self._new_job([
            new_row(name="A", sku="D-1", price="100", discount_percent="20"),
            new_row(name="B", sku="D-2", price="100", discount_percent="120"),
            new_row(name="C", sku="D-3", price="100", discount_price="150"),
            new_row(name="D", sku="D-4", price="100", discount_price="80", discount_start="2999-01-01"),
            new_row(name="E", sku="D-5", price="100", discount_percent="10", discount_price="50")])
        self.assertEqual((job.valid_rows, job.invalid_rows), (2, 3))
        self._run(job)
        get = lambda sku: self.Offer.search([("seller_sku", "=", sku), ("vendor_id", "=", self.vendor.id)])
        self.assertEqual(get("D-1").discount_state, "active")
        self.assertEqual(get("D-4").discount_state, "scheduled")
        self.assertEqual(get("D-1").effective_price, 80.0)

    def test_discount_refused_when_the_master_switch_is_off(self):
        self.param.set_param("leaders_marketplace.vendor_discounts_enabled", "False")
        job = self._new_job([new_row(name="A", sku="D-1", price="100", discount_percent="20")])
        self.assertEqual(job.invalid_rows, 1)
        self.assertIn("not enabled", self._errors(job)[0][3])


@tagged("post_install", "-at_install")
class TestVendorImportApply(ImportCommon):

    def _get(self, sku):
        return self.Offer.search([("seller_sku", "=", sku), ("vendor_id", "=", self.vendor.id)])

    def test_confirm_applies_only_valid_rows_as_drafts(self):
        job = self._new_job([
            new_row(name="Mug", description="Nice", sku="A-1", price="9.5", category="Import Kitchen", initial_qty="7"),
            new_row(name="", sku="A-2", price="1"),
        ])
        self.assertEqual(self.Offer.search_count([("seller_sku", "=", "A-1")]), 0)
        self._run(job)
        self.assertEqual((job.state, job.applied_rows, job.failed_rows), ("done", 1, 0))
        offer = self._get("A-1")
        self.assertEqual(offer.state, "draft")
        self.assertEqual(offer.price, 9.5)
        tmpl = offer.product_tmpl_id
        self.assertEqual(tmpl.marketplace_state, "draft")
        self.assertEqual(tmpl.marketplace_owner_vendor_id, self.vendor)
        self.assertTrue(tmpl.is_storable)
        self.assertEqual(tmpl.public_categ_ids, self.category)
        quant = self.env["stock.quant"].search([
            ("product_id", "=", offer.product_id.id), ("owner_id", "=", self.vendor.id),
            ("location_id", "=", self.vendor.vendor_location_id.id)])
        self.assertEqual(sum(quant.mapped("quantity")), 7.0)
        self.assertFalse(self._get("A-2"))

    def test_batches_are_resumable(self):
        self.param.set_param(BATCH, "2")
        job = self._new_job([new_row(name="P%s" % i, sku="B-%s" % i, price="1") for i in range(5)])
        job.action_confirm()
        self.Import.cron_process_imports()
        self.assertEqual((job.state, job.applied_rows), ("processing", 2))
        self.Import.cron_process_imports()
        self.assertEqual((job.state, job.applied_rows), ("processing", 4))
        self.Import.cron_process_imports()
        self.assertEqual((job.state, job.applied_rows), ("done", 5))
        self.Import.cron_process_imports()
        self.assertEqual(self.Offer.search_count([
            ("vendor_id", "=", self.vendor.id), ("seller_sku", "in", ["B-%s" % i for i in range(5)])]), 5)

    def test_rows_are_rechecked_at_apply(self):
        job = self._new_job([new_row(name="A", sku="R-1", price="1"), new_row(name="B", sku="R-2", price="1")])
        self.assertEqual(job.valid_rows, 2)
        other = self.env["product.product"].create({"name": "Other", "type": "consu", "is_storable": True})
        self.Offer.create({
            "product_tmpl_id": other.product_tmpl_id.id, "product_id": other.id, "vendor_id": self.vendor.id,
            "seller_sku": "R-1", "price": 1.0, "fulfillment_type": "fbm",
            "stock_location_id": self.vendor._marketplace_stock_location("fbm").id})
        self._run(job)
        self.assertEqual((job.applied_rows, job.failed_rows), (1, 1))
        self.assertIn("Row 2 failed", job.log)
        self.assertTrue(self._get("R-2"))

    def test_only_confirmed_valid_jobs_apply(self):
        job = self._new_job([new_row(name="", sku="X-1", price="1")])
        with self.assertRaises(Exception):
            job.action_confirm()
        ok = self._new_job([new_row(name="A", sku="X-2", price="1")])
        self.Import.cron_process_imports()
        self.assertFalse(self._get("X-2"))
        ok.action_confirm()
        self.Import.cron_process_imports()
        self.assertTrue(self._get("X-2"))

    def test_frozen_vendor_import_stops(self):
        job = self._new_job([new_row(name="A", sku="Z-1", price="1")])
        job.action_confirm()
        self.vendor.vendor_state = "frozen"
        self.Import.cron_process_imports()
        self.assertEqual(job.state, "failed")
        self.assertFalse(self._get("Z-1"))

    def test_submit_after_import(self):
        job = self._new_job([new_row(name="A", sku="S-1", price="5")], submit=True)
        self._run(job)
        offer = self._get("S-1")
        self.assertEqual(offer.state, "pending")
        self.assertEqual(offer.product_tmpl_id.marketplace_state, "pending")

    def test_image_failure_is_a_warning_and_the_product_is_created(self):
        job = self._new_job([new_row(name="A", sku="I-1", price="5", image_url="http://93.184.216.34/a.png")])
        with patch(FETCH, side_effect=SafeFetchError("timeout")):
            self._run(job)
        self.assertEqual(job.applied_rows, 1)
        offer = self._get("I-1")
        self.assertFalse(offer.product_tmpl_id.image_1920)
        self.assertIn(("warning", "image_url"), [(lvl, c) for r, c, lvl, m in self._errors(job)])

    def test_image_is_downloaded(self):
        job = self._new_job([new_row(name="A", sku="I-2", price="5", image_url="http://93.184.216.34/a.png")])
        with patch(FETCH, return_value=PNG) as get:
            self._run(job)
        self.assertEqual(get.call_args.kwargs["timeout"], 10)
        self.assertTrue(self._get("I-2").product_tmpl_id.image_1920)

    def test_image_fetch_guards(self):
        fetch = self.Import._leaders_fetch_image
        with patch(FETCH, side_effect=SafeFetchError("timeout")):
            self.assertIn("timed out", fetch("http://93.184.216.34/a.png")[1])
        with patch(FETCH, return_value=b"<html>nope</html>"):
            self.assertIn("did not return an image", fetch("http://93.184.216.34/a.png")[1])
        with patch(FETCH, side_effect=SafeFetchError("too_large")):
            self.assertIn("too large", fetch("http://93.184.216.34/a.png")[1])
        with patch(FETCH, side_effect=SafeFetchError("status", 404)):
            self.assertIn("HTTP 404", fetch("http://93.184.216.34/a.png")[1])
        with patch(FETCH, return_value=b""):
            self.assertIn("empty", fetch("http://93.184.216.34/a.png")[1])
        # the network guards themselves are covered in test_vendor_import_ssrf.py
        with patch("odoo.addons.leaders_marketplace.tools.safe_fetch._request") as request:
            self.assertIn("private", fetch("http://127.0.0.1/a.png")[1])
            self.assertIn("http", fetch("ftp://93.184.216.34/a.png")[1])
            request.assert_not_called()

    def test_catalog_offers(self):
        headers = ["barcode", "internal_reference", "sku", "price", "fulfillment", "initial_qty"]
        dup1 = self.env["product.product"].create({"name": "Dup 1", "default_code": "DUP-REF", "type": "consu", "sale_ok": True})
        dup2 = self.env["product.product"].create({"name": "Dup 2", "default_code": "DUP-REF", "type": "consu", "sale_ok": True})
        (dup1 | dup2).product_tmpl_id.write({"marketplace_state": "published"})
        job = self._job(headers, [
            ["6223001111111", "", "C-1", "20", "fbm", "4"],
            ["", "NOPE", "C-2", "20", "", ""],
            ["", "DUP-REF", "C-3", "20", "", ""],
            ["6223001111111", "", "C-4", "20", "fbm", ""],
            ["", "CAT-REF-1", "C-5", "20", "fbl", ""],
            ["", "", "C-6", "20", "", ""],
        ], kind="catalog_offers")
        self.assertEqual((job.valid_rows, job.invalid_rows), (2, 4))
        msgs = {r: m for r, c, l, m in self._errors(job) if l == "error"}
        self.assertIn("No published catalog product", msgs[3])
        self.assertIn("ambiguous", msgs[4])
        self.assertIn("already have an offer", msgs[5])
        self._run(job)
        offer = self._get("C-1")
        self.assertEqual((offer.product_id, offer.state), (self.catalog, "draft"))
        self.assertTrue(self._get("C-5"))

    def test_catalog_offers_need_the_catalog_setting(self):
        self.param.set_param("leaders_marketplace.catalog_offers_enabled", "False")
        job = self._job(["barcode", "sku", "price"], [["6223001111111", "C-1", "20"]], kind="catalog_offers")
        self.assertEqual(job.valid_rows, 0)

    def test_update_by_seller_sku(self):
        headers = ["sku", "price", "stock", "discount_percent", "discount_price", "discount_start",
                   "discount_end", "clear_discount"]
        job = self._job(headers, [
            ["FBM-1", "120", "9", "25", "", "", "", ""],
            ["FBL-1", "", "5", "", "", "", "", ""],
            ["NOPE", "1", "", "", "", "", "", ""],
            ["FBM-1", "1", "", "", "", "", "", ""],
        ], kind="update")
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 3))
        self._run(job)
        offer = self.fbm_offer
        self.assertEqual(offer.price, 120.0)
        self.assertEqual(offer.discount_state, "active")
        quant = self.env["stock.quant"].search([
            ("product_id", "=", self.fbm_product.id), ("owner_id", "=", self.vendor.id),
            ("location_id", "=", self.vendor.vendor_location_id.id)])
        self.assertEqual(sum(quant.mapped("quantity")), 9.0)
        job = self._job(headers, [["FBM-1", "", "", "", "", "", "", "yes"]], kind="update")
        self._run(job)
        self.assertEqual(offer.discount_state, "none")

    def test_update_stock_below_reserved_is_refused(self):
        order = self._order([(self.fbm_product, 3)])
        order.action_confirm()
        job = self._job(["sku", "stock"], [["FBM-1", "1"], ["FBM-1", "10"]], kind="update")
        self.assertEqual(job.invalid_rows, 2)  # duplicate, and below the reserved quantity
        self.assertIn("reserved", " ".join(m for _r, _c, _l, m in self._errors(job)))

    def test_update_negative_and_empty_rows(self):
        job = self._job(["sku", "price", "stock"], [["FBM-1", "-1", ""], ["FBM-1", "", "-2"], ["FBM-1", "", ""]],
                        kind="update")
        self.assertEqual(job.valid_rows, 0)


@tagged("post_install", "-at_install")
class TestVendorImportPortal(HttpCase, MarketplacePortalUserCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.param = cls.env["ir.config_parameter"].sudo()
        cls.param.set_param(PARAM, "True")
        cls.other = cls.env["res.partner"].create({
            "name": "Import Rival", "is_marketplace_vendor": True, "vendor_state": "approved"})
        cls.Import = cls.env["leaders.vendor.import"]
        cls.rival_job = cls.Import.create({
            "vendor_id": cls.other.id, "kind": "new_products", "filename": "r.csv",
            "file": base64.b64encode(make_csv(NEW_HEADERS, [new_row(name="R", sku="RV-1", price="1")]))})
        cls.rival_job.action_validate()

    def setUp(self):
        super().setUp()
        self.authenticate(self.owner_user.login, PORTAL_PASSWORD)

    def _upload(self, rows, name="up.csv"):
        token = self._csrf("/my/vendor/import")
        response = self.url_open("/my/vendor/import/upload", data={"csrf_token": token, "kind": "new_products"},
                                 files={"file": (name, make_csv(NEW_HEADERS, rows))})
        self.assertEqual(response.status_code, 200)
        return self.Import.search([("vendor_id", "=", self.vendor.id)], order="id desc", limit=1)

    def test_feature_off_is_404_everywhere(self):
        self.param.set_param(PARAM, "False")
        for url in ("/my/vendor/import", "/my/vendor/import/template/update.csv",
                    "/my/vendor/import/%s" % self.rival_job.id):
            self.assertEqual(self.url_open(url).status_code, 404, url)
        self.assertNotIn("/my/vendor/import", self.url_open("/my/vendor/products").text)

    def test_link_visible_when_on(self):
        self.assertIn("/my/vendor/import", self.url_open("/my/vendor/products").text)
        page = self.url_open("/my/vendor/import")
        self.assertEqual(page.status_code, 200)
        self.assertIn("template/eq_new_sale.xlsx", page.text)
        self.assertNotIn("template/new_products.xlsx", page.text)  # replaced by the equipment sheets

    def test_upload_confirm_and_download(self):
        job = self._upload([new_row(name="Web A", sku="W-1", price="3"), new_row(name="", sku="W-2", price="3")])
        self.assertEqual((job.state, job.valid_rows, job.invalid_rows), ("validated", 1, 1))
        page = self.url_open("/my/vendor/import/%s" % job.id)
        self.assertIn("Confirm import of", page.text)
        for fmt in ("csv", "xlsx"):
            response = self.url_open("/my/vendor/import/%s/errors.%s" % (job.id, fmt))
            self.assertEqual(response.status_code, 200)
            self.assertIn("attachment", response.headers["Content-Disposition"])
        self.assertIn(b"name", self.url_open("/my/vendor/import/%s/errors.csv" % job.id).content)
        token = self._csrf("/my/vendor/import/%s" % job.id)
        self.url_open("/my/vendor/import/%s/confirm" % job.id, data={"csrf_token": token})
        self.assertEqual(job.state, "confirmed")
        self.Import.cron_process_imports()
        self.assertEqual(job.state, "done")
        self.assertTrue(self.env["leaders.marketplace.offer"].search([("seller_sku", "=", "W-1")]))

    def test_template_download(self):
        for fmt in ("csv", "xlsx"):
            response = self.url_open("/my/vendor/import/template/new_products.%s" % fmt)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.content)
        self.assertEqual(self.url_open("/my/vendor/import/template/bogus.csv").status_code, 404)

    def test_bad_upload_shows_an_error(self):
        token = self._csrf("/my/vendor/import")
        response = self.url_open("/my/vendor/import/upload", data={"csrf_token": token, "kind": "new_products"},
                                 files={"file": ("x.txt", b"hello")})
        self.assertIn("Upload an .xlsx or .csv file", response.text)

    def test_other_vendors_job_is_404(self):
        job = self.rival_job
        self.assertEqual(self.url_open("/my/vendor/import/%s" % job.id).status_code, 404)
        self.assertEqual(self.url_open("/my/vendor/import/%s/errors.csv" % job.id).status_code, 404)
        token = self._csrf("/my/vendor/import")
        response = self.url_open("/my/vendor/import/%s/confirm" % job.id, data={"csrf_token": token})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(job.state, "validated")

    def test_frozen_vendor_cannot_import(self):
        self.vendor.vendor_state = "frozen"
        self.assertIn(self.url_open("/my/vendor/import").status_code, (401, 403))


@tagged("post_install", "-at_install")
class TestVendorImportForTheVendor(ImportCommon):
    """BUG-01006: the team uploads the sheet a vendor sent by e-mail, on the vendor's behalf."""

    def test_the_team_uploads_a_sheet_for_a_vendor_and_confirms_it(self):
        sheet = make_csv(NEW_HEADERS, [new_row(name="Sent By Mail", sku="", price="12", initial_qty="3")])
        wizard = self.env["leaders.vendor.import.wizard"].create({
            "vendor_id": self.vendor.id, "kind": "new_products",
            "file": base64.b64encode(sheet), "filename": "vendor_sheet.csv"})
        action = wizard.action_upload()
        job = self.Import.browse(action["res_id"])
        self.assertEqual((job.vendor_id, job.user_id, job.state, job.valid_rows), (self.vendor, self.env.user, "validated", 1))
        job.action_confirm()
        while job.state in ("confirmed", "processing"):
            self.Import.cron_process_imports()
        offer = self.Offer.search([("vendor_id", "=", self.vendor.id), ("product_tmpl_id.name", "=", "Sent By Mail")])
        self.assertEqual((len(offer), offer.price, offer.available_qty()), (1, 12.0, 3.0))
        self.assertTrue(offer.seller_sku)

    def test_reviewers_are_told_when_a_vendor_sends_a_product_for_review(self):
        """BUG-01019: a vendor's product waiting for review reaches the reviewers' inbox, from any category."""
        reviewer = self.env["res.users"].create({
            "name": "Sheet Reviewer", "login": "sheet.reviewer@example.com",
            "groups_id": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("leaders_marketplace.group_marketplace_reviewer").id])]})
        Tmpl = self.env["product.template"]
        mine = Tmpl.create({"name": "Waits For Review", "marketplace_owner_vendor_id": self.vendor.id,
                            "marketplace_state": "draft"})
        theirs = Tmpl.create({"name": "Admin Made", "marketplace_state": "draft"})
        Message = self.env["mail.message"]

        def told(tmpl):
            return Message.search_count([("model", "=", "product.template"), ("res_id", "=", tmpl.id),
                                         ("message_type", "=", "user_notification"),
                                         ("partner_ids", "in", reviewer.partner_id.ids)])
        mine.write({"marketplace_state": "pending"})
        theirs.write({"marketplace_state": "pending"})
        self.assertEqual((told(mine), told(theirs)), (1, 0))  # only a vendor's product is announced
        mine.write({"marketplace_state": "pending", "name": "Waits For Review 2"})
        self.assertEqual(told(mine), 1)  # already waiting: no second notice
        mine.write({"marketplace_state": "draft"})
        mine.write({"marketplace_state": "pending"})
        self.assertEqual(told(mine), 2)
        # the menu lists every product waiting, whatever its category
        menu = self.env.ref("leaders_marketplace.menu_marketplace_products_to_review")
        self.assertIn(menu.id, self.env["ir.ui.menu"].with_user(reviewer)._visible_menu_ids())
        domain = self.env.ref("leaders_marketplace.action_marketplace_products_to_review").domain
        self.assertIn(mine, Tmpl.search(eval(domain)))

    def test_the_reviewer_publishes_the_selected_products_in_one_go(self):
        reviewer = self.env["res.users"].create({
            "name": "Bulk Reviewer", "login": "bulk.reviewer@example.com",
            "groups_id": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("leaders_marketplace.group_marketplace_reviewer").id])]})
        Tmpl = self.env["product.template"]
        ready = Tmpl.create({"name": "Bulk Ready", "marketplace_owner_vendor_id": self.vendor.id,
                             "marketplace_state": "pending"})
        also = Tmpl.create({"name": "Bulk Ready 2", "marketplace_owner_vendor_id": self.vendor.id,
                            "marketplace_state": "pending"})
        draft = Tmpl.create({"name": "Bulk Draft", "marketplace_owner_vendor_id": self.vendor.id,
                             "marketplace_state": "draft"})
        result = (ready | also | draft).with_user(reviewer).action_marketplace_publish_selected()
        self.assertEqual((ready.marketplace_state, also.marketplace_state, draft.marketplace_state),
                         ("published", "published", "draft"))
        self.assertTrue(ready.is_published and also.is_published and not draft.is_published)
        self.assertEqual(result["params"]["type"], "warning")
        self.assertIn("Bulk Draft", result["params"]["message"])
        self.assertIn("2 product(s) published.", result["params"]["message"])
        # a user without the reviewer role cannot publish
        plain = self.env["res.users"].create({"name": "No Role", "login": "no.role@example.com",
                                              "groups_id": [Command.set([self.env.ref("base.group_user").id])]})
        waiting = Tmpl.create({"name": "Bulk Waits", "marketplace_owner_vendor_id": self.vendor.id,
                               "marketplace_state": "pending"})
        with self.assertRaises(Exception):
            waiting.with_user(plain).action_marketplace_publish_selected()
        self.assertEqual(waiting.marketplace_state, "pending")

    def test_the_menu_is_visible_to_a_marketplace_manager(self):
        """The first live release hid it: a menu is shown only when its action's model grants read access."""
        manager = self.env["res.users"].create({
            "name": "Sheet Manager", "login": "sheet.manager@example.com",
            "groups_id": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("leaders_marketplace.group_marketplace_manager").id])]})
        menu = self.env.ref("leaders_marketplace.menu_vendor_import_wizard")
        self.assertIn(menu.id, self.env["ir.ui.menu"].with_user(manager)._visible_menu_ids())
        self.assertIn(self.env.ref("leaders_marketplace.menu_vendor_imports").id,
                      self.env["ir.ui.menu"].with_user(manager)._visible_menu_ids())
        # the wizard really opens and uploads for that manager
        wizard = self.env["leaders.vendor.import.wizard"].with_user(manager).create({
            "vendor_id": self.vendor.id, "kind": "new_products",
            "file": base64.b64encode(make_csv(NEW_HEADERS, [new_row(name="By Manager", price="7")])),
            "filename": "m.csv"})
        job = self.Import.browse(wizard.action_upload()["res_id"])
        self.assertEqual((job.state, job.user_id), ("validated", manager))

    def test_the_wizard_refuses_a_missing_or_wrong_file(self):
        wizard = self.env["leaders.vendor.import.wizard"].create({"vendor_id": self.vendor.id, "kind": "update"})
        with self.assertRaises(UserError):
            wizard.action_upload()
        wizard.write({"file": base64.b64encode(b"x"), "filename": "sheet.pdf"})
        with self.assertRaises(UserError):
            wizard.action_upload()


@tagged("post_install", "-at_install")
class TestVendorImportTemplateForTheTeam(HttpCase, MarketplacePortalUserCommon):

    def test_the_template_download_is_for_the_team_only(self):
        url = "/leaders/admin/import/template/new_products.csv"
        self.authenticate(self.owner_user.login, PORTAL_PASSWORD)
        self.assertEqual(self.url_open(url).status_code, 404)  # the vendor (portal user) is signed in
        self.authenticate("admin", "admin")
        response = self.url_open(url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("name,description,category", response.text)
        self.assertNotIn(",sku,", response.text)

    def test_a_new_vendor_must_choose_how_to_sell_before_any_vendor_page(self):
        """BUG-01013: the welcome page gated the dashboard only; every vendor page now sends the owner there."""
        self.vendor.leaders_contract_onboarded = False
        self.authenticate(self.owner_user.login, PORTAL_PASSWORD)
        for path in ("/my/vendor", "/my/vendor/products", "/my/vendor/orders", "/my/vendor/products/new"):
            response = self.url_open(path, allow_redirects=False)
            self.assertEqual(response.status_code, 303, path)
            self.assertTrue(response.headers["Location"].endswith("/my/vendor/welcome"), path)
        self.assertEqual(self.url_open("/my/vendor/welcome", allow_redirects=False).status_code, 200)
        self.vendor.leaders_contract_onboarded = True
        self.assertEqual(self.url_open("/my/vendor/products", allow_redirects=False).status_code, 200)
