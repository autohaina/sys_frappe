# Copyright (c) 2018, Frappe Technologies Pvt. Ltd. and Contributors
# License: MIT. See LICENSE
import io

from pypdf import PdfReader

import frappe
import frappe.utils.pdf as pdfgen
from frappe.core.doctype.file.test_file import make_test_image_file
from frappe.tests.utils import FrappeTestCase


class TestPdf(FrappeTestCase):
	@property
	def html(self):
		return """<style>
			.print-format {
			 margin-top: 0mm;
			 margin-left: 10mm;
			 margin-right: 0mm;
			}
			</style>
			<p>This is a test html snippet</p>
			<div class="more-info">
				<a href="http://test.com">Test link 1</a>
				<a href="/about">Test link 2</a>
				<a href="login">Test link 3</a>
				<img src="/assets/frappe/test.jpg">
			</div>
			<div style="background-image: url('/assets/frappe/bg.jpg')">
				Please mail us at <a href="mailto:test@example.com">email</a>
			</div>"""

	def runTest(self):
		self.test_read_options_from_html()

	def test_read_options_from_html(self):
		_, html_options = pdfgen.read_options_from_html(self.html)
		self.assertTrue(html_options["margin-top"] == "0")
		self.assertTrue(html_options["margin-left"] == "10mm")
		self.assertTrue(html_options["margin-right"] == "0")

		html_1 = """<style>
			.print-format {
				margin-top: 0mm;
				margin-left: 10mm;
			}
			.print-format .more-info {
				margin-right: 15mm;
			}
			.print-format, .more-info {
				margin-bottom: 20mm;
			}
			</style>
			<div class="more-info">Hello</div>
		"""
		_, options = pdfgen.read_options_from_html(html_1)

		self.assertTrue(options["margin-top"] == "0")
		self.assertTrue(options["margin-left"] == "10mm")
		self.assertTrue(options["margin-bottom"] == "20mm")
		# margin-right was for .more-info (child of .print-format)
		# so it should not be extracted into options
		self.assertFalse(options.get("margin-right"))

	def test_empty_style(self):
		html = """<style></style>
			<div class="more-info">Hello</div>
		"""
		_, options = pdfgen.read_options_from_html(html)
		self.assertTrue(options)

	def test_pdf_encryption(self):
		password = "qwe"
		pdf = pdfgen.get_pdf(self.html, options={"password": password})
		reader = PdfReader(io.BytesIO(pdf))
		self.assertTrue(reader.is_encrypted)
		self.assertTrue(reader.decrypt(password))

	def test_pdf_generation_as_a_user(self):
		frappe.set_user("Administrator")
		pdf = pdfgen.get_pdf(self.html)
		self.assertTrue(pdf)

	def test_private_images_in_pdf(self):
		with make_test_image_file(private=True) as file:
			html = f""" <div>
				<img src="{file.file_url}" class='responsive'>
				<img src="{file.unique_url}" class='responsive'>
			</div>
			"""

			pdf = pdfgen.get_pdf(html)

		# If image was actually retrieved then size will be  in few kbs, else bytes.
		self.assertGreaterEqual(len(pdf), 10_000)

	def test_pdf_contains_js_detection_and_cycles(self):
		from pypdf import PdfWriter
		from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject

		# 1. Clean multi-page PDF -> False
		clean_writer = PdfWriter()
		clean_writer.add_blank_page(width=200, height=200)
		clean_writer.add_blank_page(width=200, height=200)
		clean_buf = io.BytesIO()
		clean_writer.write(clean_buf)
		self.assertFalse(pdfgen.pdf_contains_js(clean_buf.getvalue()))

		# 2. Catalog-level add_js (/Root IndirectObject -> /Names -> /JavaScript) -> True
		js_writer = PdfWriter()
		js_writer.add_blank_page(width=200, height=200)
		js_writer.add_js("app.alert('xss');")
		js_buf = io.BytesIO()
		js_writer.write(js_buf)
		self.assertTrue(pdfgen.pdf_contains_js(js_buf.getvalue()))

		# 3. Indirect /OpenAction with /S /JavaScript -> True
		oa_writer = PdfWriter()
		oa_writer.add_blank_page(width=200, height=200)
		oa_ref = oa_writer._add_object(
			DictionaryObject({NameObject("/S"): NameObject("/JavaScript")})
		)
		oa_writer._root_object[NameObject("/OpenAction")] = oa_ref
		oa_buf = io.BytesIO()
		oa_writer.write(oa_buf)
		self.assertTrue(pdfgen.pdf_contains_js(oa_buf.getvalue()))

		# 4. Page annotation (/Annots -> indirect /Annot -> /A -> /JS) + cyclic object reference -> True
		annot_writer = PdfWriter()
		page = annot_writer.add_blank_page(width=200, height=200)
		cyclic_dict = DictionaryObject()
		cyclic_ref = annot_writer._add_object(cyclic_dict)
		cyclic_dict[NameObject("/Self")] = cyclic_ref
		annot_ref = annot_writer._add_object(
			DictionaryObject(
				{
					NameObject("/Type"): NameObject("/Annot"),
					NameObject("/Subtype"): NameObject("/Link"),
					NameObject("/Cycle"): cyclic_ref,
					NameObject("/A"): DictionaryObject(
						{
							NameObject("/S"): NameObject("/JavaScript"),
							NameObject("/JS"): TextStringObject("app.alert(1)"),
						}
					),
				}
			)
		)
		page[NameObject("/Annots")] = ArrayObject([cyclic_ref, annot_ref])
		annot_buf = io.BytesIO()
		annot_writer.write(annot_buf)
		self.assertTrue(pdfgen.pdf_contains_js(annot_buf.getvalue()))

		# 5. Clean PDF with cyclic dictionary reference -> False (no RecursionError)
		cycle_clean_writer = PdfWriter()
		c_page = cycle_clean_writer.add_blank_page(width=200, height=200)
		loop_dict = DictionaryObject()
		loop_ref = cycle_clean_writer._add_object(loop_dict)
		loop_dict[NameObject("/Loop")] = loop_ref
		c_page[NameObject("/PieceInfo")] = loop_ref
		cycle_clean_buf = io.BytesIO()
		cycle_clean_writer.write(cycle_clean_buf)
		self.assertFalse(pdfgen.pdf_contains_js(cycle_clean_buf.getvalue()))

		# 6. Encrypted PDF -> False without unhandled FileNotDecryptedError
		enc_writer = PdfWriter()
		enc_writer.add_blank_page(width=200, height=200)
		enc_writer.encrypt("secret123")
		enc_buf = io.BytesIO()
		enc_writer.write(enc_buf)
		self.assertFalse(pdfgen.pdf_contains_js(enc_buf.getvalue()))

		# 7. File DocType upload blocks JS-containing PDF
		evil_file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": "malicious_js_test.pdf",
				"content": js_buf.getvalue(),
				"is_private": 1,
			}
		)
		self.assertRaises(frappe.ValidationError, evil_file.insert)
