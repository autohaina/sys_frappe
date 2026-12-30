# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: MIT. See LICENSE

import json
from unittest.mock import patch

import frappe
from frappe.desk.form.linked_with import get_linked_docs, get_linked_doctypes
from frappe.desk.form.utils import _sort_field_fallback, add_comment, get_next, remove_attachments
from frappe.tests.test_model_utils import set_user
from frappe.tests.utils import FrappeTestCase


def make_test_doc():
	doc = frappe.new_doc("ToDo")
	doc.description = "Bulk attachment delete test"
	doc.save()
	return doc


class TestForm(FrappeTestCase):
	def _make_attachment(self, doc, file_name, content):
		return frappe.get_doc(
			{
				"doctype": "File",
				"file_name": file_name,
				"attached_to_doctype": doc.doctype,
				"attached_to_name": doc.name,
				"content": content,
			}
		).insert()

	def test_linked_with(self):
		results = get_linked_docs("Role", "System Manager", linkinfo=get_linked_doctypes("Role"))
		self.assertTrue("User" in results)
		self.assertTrue("DocType" in results)

	def test_remove_attachments_deletes_multiple_files(self):
		doc = make_test_doc()
		file_1 = self._make_attachment(doc, "bulk-delete-1.txt", "one")
		file_2 = self._make_attachment(doc, "bulk-delete-2.txt", "two")

		result = remove_attachments(doc.doctype, doc.name, json.dumps([file_1.name, file_2.name]))

		self.assertCountEqual(result["deleted"], [file_1.name, file_2.name])
		self.assertEqual(result["failed"], [])
		self.assertFalse(frappe.db.exists("File", file_1.name))
		self.assertFalse(frappe.db.exists("File", file_2.name))

	def test_remove_attachments_rejects_files_from_other_documents(self):
		doc = make_test_doc()
		other_doc = make_test_doc()
		file_1 = self._make_attachment(doc, "same-doc.txt", "one")
		other_file = self._make_attachment(other_doc, "other-doc.txt", "two")

		result = remove_attachments(doc.doctype, doc.name, json.dumps([file_1.name, other_file.name]))

		self.assertEqual(result["deleted"], [file_1.name])
		self.assertEqual(result["failed"][0]["file_id"], other_file.name)
		self.assertTrue(frappe.db.exists("File", other_file.name))

	def test_remove_attachments_returns_partial_failures(self):
		doc = make_test_doc()
		file_1 = self._make_attachment(doc, "partial-1.txt", "one")
		file_2 = self._make_attachment(doc, "partial-2.txt", "two")

		original_delete_doc = frappe.delete_doc

		def fake_delete_doc(doctype, name, *args, **kwargs):
			if name == file_2.name:
				raise frappe.ValidationError("boom")
			return original_delete_doc(doctype, name, *args, **kwargs)

		with patch("frappe.delete_doc", side_effect=fake_delete_doc):
			result = remove_attachments(doc.doctype, doc.name, json.dumps([file_1.name, file_2.name]))

		self.assertEqual(result["deleted"], [file_1.name])
		self.assertEqual(result["failed"][0]["file_id"], file_2.name)
		self.assertIn("boom", result["failed"][0]["error"])
		self.assertFalse(frappe.db.exists("File", file_1.name))
		self.assertTrue(frappe.db.exists("File", file_2.name))

	def test_add_comment_ignores_client_supplied_author(self):
		todo = frappe.get_doc(doctype="ToDo", description="comment author test").insert()
		user = "test@example.com"
		with set_user(user):
			comment = add_comment(
				"ToDo", todo.name, "spoof attempt", comment_email="Administrator", comment_by="Administrator"
			)

		self.assertEqual(comment.comment_email, user)
		self.assertEqual(comment.comment_by, frappe.utils.get_fullname(user))

	def test_savedocs_cancel_keeps_stored_values(self):
		from frappe.desk.form.save import savedocs

		doc = self.make_submitted_doc()
		savedocs(doc=frappe.as_json(doc.as_dict() | {"test": "changed"}), action="Cancel")

		doc.reload()
		self.assertEqual((doc.docstatus, doc.test), (2, "original"))

	def test_cancel_ignores_non_workflow_field(self):
		from frappe.desk.form.save import cancel

		doc = self.make_submitted_doc()
		cancel(doc.doctype, doc.name, workflow_state_fieldname="test", workflow_state="changed")

		doc.reload()
		self.assertEqual((doc.docstatus, doc.test), (2, "original"))

	def make_submitted_doc(self):
		from frappe.automation.doctype.auto_repeat.test_auto_repeat import create_submittable_doctype

		create_submittable_doctype("Test Cancel Scope")
		# drop only the docs added by this test; clearing the whole list would also
		# wipe docs left by earlier tests, which later tests rely on
		docs = frappe.response.docs
		count = len(docs)
		self.addCleanup(lambda: docs.__delitem__(slice(count, None)))
		doc = frappe.get_doc(doctype="Test Cancel Scope", test="original").insert()
		doc.submit()
		return doc

	def test_sort_field_fallback(self):
		self.assertIsNone(_sort_field_fallback("Note", "name"))
		self.assertIsNone(_sort_field_fallback("Note", "creation"))
		self.assertIsNone(_sort_field_fallback("Note", "public"))
		self.assertEqual(_sort_field_fallback("Note", "expire_notification_on"), "0001-01-01")
		self.assertEqual(_sort_field_fallback("Event Notifications", "time"), "00:00:00")
		self.assertEqual(_sort_field_fallback("Note", "title"), "")
		self.assertEqual(_sort_field_fallback("Note", "nonexistent_field_xyz"), "")

	def test_get_next_with_null_sort_field(self):
		notes = []
		for i, expire in enumerate([None, "2099-01-01", None]):
			note = frappe.get_doc(
				{
					"doctype": "Note",
					"title": f"test_navigate_null_{frappe.generate_hash(length=8)}_{i}",
					"expire_notification_on": expire,
				}
			).insert(ignore_permissions=True)
			notes.append(note.name)

		try:
			filters = {"name": ["in", notes]}

			next_name = get_next(
				"Note",
				notes[0],
				prev=0,
				sort_field="expire_notification_on",
				sort_order="asc",
				filters=filters,
			)
			self.assertIsNotNone(next_name)
			self.assertIn(next_name, notes)

			prev_name = get_next(
				"Note",
				notes[1],
				prev=1,
				sort_field="expire_notification_on",
				sort_order="asc",
				filters=filters,
			)
			self.assertIsNotNone(prev_name)
			self.assertIn(prev_name, [notes[0], notes[2]])
		finally:
			for name in notes:
				frappe.delete_doc("Note", name, force=1, ignore_permissions=True)
