"""The product sheets follow the language of the person who downloads them, and the errors say where the mistake is.

Found by running the import and the export in a real browser, as the vendor and as the back office."""
import base64
import csv
import io
import re
from unittest.mock import patch

import openpyxl

from odoo.tests import tagged

from ..models import vendor_import as base
from .test_vendor_import import ImportCommon, NEW_HEADERS, new_row, make_csv

ARABIC = re.compile("[\u0600-\u06FF]")


class ArabicCommon(ImportCommon):

    def setUp(self):
        super().setUp()
        # the messages are asserted in English whatever the language of the database the tests run on
        self.Import = self.Import.with_context(lang="en_US")

    def _arabic(self):
        """The test database may not have Arabic installed: what the code asks (is this an Arabic job) is faked."""
        return patch.object(type(self.Import), "_leaders_is_arabic", lambda rec: True)

    def _header(self, kind, fmt="csv", arabic=False):
        if arabic:
            with self._arabic():
                content, _mime, _name = self.Import._leaders_build_template(kind, fmt)
        else:
            content, _mime, _name = self.Import._leaders_build_template(kind, fmt)
        if fmt == "csv":
            return next(csv.reader(io.StringIO(content.decode("utf-8-sig"))))
        return [c.value for c in openpyxl.load_workbook(io.BytesIO(content)).worksheets[0][1]]


@tagged("post_install", "-at_install")
class TestSheetsFollowTheLanguage(ArabicCommon):

    KINDS = ("eq_new_sale", "eq_used_rent", "spare_parts", "products", "update", "catalog_offers", "new_products")

    def test_an_arabic_vendor_gets_arabic_titles_and_an_english_one_the_keys(self):
        for kind in self.KINDS:
            for fmt in ("csv", "xlsx"):
                arabic = self._header(kind, fmt, arabic=True)
                self.assertEqual(len(arabic), len(base.COLUMNS[kind]), (kind, fmt))
                self.assertTrue(all(ARABIC.search(title) for title in arabic), (kind, fmt, arabic))
                english = self._header(kind, fmt)
                self.assertEqual(english, [column for column, _required in base.COLUMNS[kind]], (kind, fmt))

    def test_the_arabic_workbook_reads_right_to_left_with_arabic_sheet_names(self):
        with self._arabic():
            content, _mime, _name = self.Import._leaders_build_template("update", "xlsx")
        book = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(book.sheetnames, ["البيانات", "التعليمات"])
        self.assertTrue(book.worksheets[0].sheet_view.rightToLeft)
        # the list of columns also gives the key the instructions are written with
        listed = [[c.value for c in row] for row in book["التعليمات"].iter_rows() if row and row[0].value == "كود المنتج (SKU)"]
        self.assertEqual(listed[0][-1], "sku")

    def test_every_arabic_title_is_read_back_as_its_key(self):
        for kind in self.KINDS:
            with self._arabic():
                titles = [self.Import._leaders_title(column, kind) for column, _r in base.COLUMNS[kind]]
            self.assertEqual([base._canon_header(title) for title in titles],
                             [column for column, _r in base.COLUMNS[kind]], kind)

    def test_an_arabic_template_filled_in_is_accepted_and_its_errors_name_the_arabic_titles(self):
        with self._arabic():
            headers = [self.Import._leaders_title(column, "new_products") for column in NEW_HEADERS]
            job = self._job(headers, [new_row(name="Mug", sku="AR-1", price="9.5"),
                                      new_row(name="Cup", sku="AR-2", price="abc"),
                                      new_row(name="", sku="AR-3", price="1")])
            rows = {(row, column): message for row, column, _level, message in job._leaders_error_rows()}
            file_header = next(csv.reader(io.StringIO(job._leaders_build_error_file("csv")[0].decode("utf-8-sig"))))
        self.assertEqual((job.state, job.valid_rows, job.invalid_rows), ("validated", 1, 2))
        self.assertIn("abc", rows[(3, "السعر")])
        self.assertIn("السعر", rows[(3, "السعر")])
        self.assertIn((4, "اسم المنتج"), rows)
        self.assertEqual(file_header, ["Row", "Column", "Level", "Message"])

    def test_english_keys_still_work_in_an_arabic_session(self):
        with self._arabic():
            job = self._new_job([new_row(name="Mug", sku="MIX-1", price="2")])
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 0))

    def test_a_message_that_names_a_key_says_the_title_instead(self):
        with self._arabic():
            job = self.Import.create({"vendor_id": self.vendor.id, "kind": "eq_new_sale", "filename": "x.csv",
                                      "file": base64.b64encode(b"x")})
            said = job._leaders_say("rent_price_day مطلوب عندما تكون rentable نعم. 'year' stays")
        self.assertIn("سعر الإيجار لليوم", said)
        self.assertIn("'year'", said)            # a value the vendor typed is never touched
        self.assertNotIn("rent_price_day", said)

    def test_a_misspelled_title_names_the_column_it_did_not_recognise(self):
        job = self._job(["name", "prise", "sku"], [["A", "1", "X-1"]])
        self.assertEqual(job.state, "failed")
        self.assertIn("Missing column(s): price", job.log)
        self.assertIn("'prise'", job.log)


@tagged("post_install", "-at_install")
class TestNumbersAsPeopleType(ArabicCommon):

    def test_the_forms_a_person_types_are_read(self):
        read = self.Import._to_number
        for text, value in (("12.5", 12.5), ("12,5", 12.5), ("1,200.50", 1200.5), ("1.200,50", 1200.5),
                            ("١٢٠٫٥", 120.5), ("٣٠٠", 300.0), ("1 200", 1200.0), ("", None)):
            self.assertEqual(read(text), value, text)

    def test_not_a_number_is_refused_whatever_it_looks_like(self):
        for text in ("abc", "nan", "inf", "12 جنيه", "1.2.3"):
            with self.assertRaises(ValueError, msg=text):
                self.Import._to_number(text)


@tagged("post_install", "-at_install")
class TestOneBadRowNeverSinksTheFile(ArabicCommon):

    def setUp(self):
        super().setUp()
        # a category that is not in the list is refused when the team does not allow vendors to add new ones
        self.env["ir.config_parameter"].sudo().set_param("leaders_marketplace.vendor_import_new_categories", "False")

    def _equipment_job(self, rows):
        keys = [column for column, _required in base.COLUMNS["eq_new_sale"]]
        return self._job(keys, [[row.get(key, "") for key in keys] for row in rows], kind="eq_new_sale")

    def test_an_unknown_category_is_a_mistake_of_its_row(self):
        """It used to fail the whole file with 'Invalid language code' (a language that is not installed)."""
        job = self._equipment_job([{"name": "A", "category": "Nobody Has This Category", "brand": "X", "capacity": "1"}])
        self.assertEqual(job.state, "validated")
        columns = {(row, column) for row, column, _level, _message in job._leaders_error_rows()}
        self.assertIn((2, "category"), columns)

    def test_a_row_that_cannot_be_checked_is_reported_on_its_row(self):
        with patch.object(type(self.Import), "_leaders_check_rules", side_effect=[RuntimeError("boom"), ([], [], {})]):
            job = self._new_job([new_row(name="A", sku="B-1", price="1"), new_row(name="B", sku="B-2", price="1")])
        self.assertEqual(job.state, "validated")
        self.assertEqual((job.valid_rows, job.invalid_rows), (1, 1))
        message = next(m for row, _c, _l, m in job._leaders_error_rows() if row == 2)
        self.assertIn("could not be checked", message)

    def test_every_problem_of_a_row_is_reported_at_once(self):
        keys = [column for column, _required in base.COLUMNS["eq_new_sale"]]
        row = dict.fromkeys(keys, "")
        row.update({"name": "A", "category": "No Such", "brand": "No Brand", "model": "M", "origin": "No Source",
                    "capacity": "abc", "capacity_unit": "kva", "warranty_months": "1", "description": "d",
                    "image_urls": "https://example.org/a.jpg, https://example.org/b.jpg, https://example.org/c.jpg"})
        job = self._job(keys, [[row[key] for key in keys]], kind="eq_new_sale")
        columns = {column for _row, column, level, _m in job._leaders_error_rows() if level == "error"}
        self.assertTrue({"capacity", "category", "brand", "origin"} <= columns, columns)


@tagged("post_install", "-at_install")
class TestUpdatingALivePrice(ImportCommon):

    def test_a_live_price_waits_for_approval_and_the_row_is_still_applied(self):
        """The warning of a live price was a bare text: the row was reported as failed after it had been applied."""
        offer = self.fbm_offer
        offer.write({"state": "active"})
        offer.product_tmpl_id.write({"marketplace_state": "published"})
        job = self._job(["sku", "price"], [["FBM-1", "777"]], kind="update")
        self.assertEqual(job.valid_rows, 1)
        self._run(job)
        self.assertEqual((job.applied_rows, job.failed_rows), (1, 0))
        warnings = [(row, column) for row, column, level, _m in job._leaders_error_rows() if level == "warning"]
        self.assertEqual(warnings, [(2, "price")])
        self.assertNotEqual(offer.price, 777.0)


@tagged("post_install", "-at_install")
class TestTheBackOfficeWizard(ImportCommon):

    def test_it_starts_on_a_sheet_the_vendor_is_offered_and_lists_the_old_ones_last(self):
        Wizard = self.env["leaders.vendor.import.wizard"]
        self.assertEqual(Wizard.default_get(["kind"])["kind"], "eq_new_sale")
        values = [value for value, _label in Wizard._selection_kind()]
        self.assertEqual(values[0], "eq_new_sale")
        self.assertEqual(set(values[-2:]), {"new_products", "equipment"})
        self.assertTrue({"new_products", "equipment", "update"} <= set(values))
