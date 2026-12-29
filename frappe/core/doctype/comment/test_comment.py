# Copyright (c) 2019, Frappe Technologies and Contributors
# License: MIT. See LICENSE
import json

import frappe
from frappe.templates.includes.comments.comments import add_comment
from frappe.tests.test_model_utils import set_user
from frappe.tests.utils import FrappeTestCase, change_settings
from frappe.website.doctype.blog_post.test_blog_post import make_test_blog


class TestComment(FrappeTestCase):
	def test_comment_creation(self):
		test_doc = frappe.get_doc(dict(doctype="ToDo", description="test"))
		test_doc.insert()
		comment = test_doc.add_comment("Comment", "test comment")

		test_doc.reload()

		# check if updated in _comments cache
		comments = json.loads(test_doc.get("_comments"))
		self.assertEqual(comments[0].get("name"), comment.name)
		self.assertEqual(comments[0].get("comment"), comment.content)

		# check document creation
		comment_1 = frappe.get_all(
			"Comment",
			fields=["*"],
			filters=dict(reference_doctype=test_doc.doctype, reference_name=test_doc.name),
		)[0]

		self.assertEqual(comment_1.content, "test comment")

	# test via blog
	def test_public_comment(self):
		test_blog = make_test_blog()

		frappe.db.delete("Comment", {"reference_doctype": "Blog Post"})
		add_comment_args = {
			"comment": "Good comment with 10 chars",
			"comment_email": "test@test.com",
			"comment_by": "Good Tester",
			"reference_doctype": test_blog.doctype,
			"reference_name": test_blog.name,
			"route": test_blog.route,
		}
		add_comment(**add_comment_args)

		self.assertEqual(
			frappe.get_all(
				"Comment",
				fields=["*"],
				filters=dict(reference_doctype=test_blog.doctype, reference_name=test_blog.name),
			)[0].published,
			1,
		)

		frappe.db.delete("Comment", {"reference_doctype": "Blog Post"})

		add_comment_args.update(comment="pleez vizits my site http://mysite.com", comment_by="bad commentor")
		add_comment(**add_comment_args)

		self.assertEqual(
			len(
				frappe.get_all(
					"Comment",
					fields=["*"],
					filters=dict(reference_doctype=test_blog.doctype, reference_name=test_blog.name),
				)
			),
			0,
		)

		# test for filtering html and css injection elements
		frappe.db.delete("Comment", {"reference_doctype": "Blog Post"})

		add_comment_args.update(comment="<script>alert(1)</script>Comment", comment_by="hacker")
		add_comment(**add_comment_args)
		self.assertEqual(
			frappe.get_all(
				"Comment",
				fields=["content"],
				filters=dict(reference_doctype=test_blog.doctype, reference_name=test_blog.name),
			)[0]["content"],
			"Comment",
		)

		test_blog.delete()

	@change_settings("Blog Settings", {"allow_guest_to_comment": 0})
	def test_guest_cannot_comment(self):
		test_blog = make_test_blog()
		with set_user("Guest"):
			self.assertEqual(
				add_comment(
					comment="Good comment with 10 chars",
					comment_email="mail@example.org",
					comment_by="Good Tester",
					reference_doctype="Blog Post",
					reference_name=test_blog.name,
					route=test_blog.route,
				),
				None,
			)

	def test_user_not_logged_in(self):
		some_system_user = frappe.db.get_value("User", {"name": ("not in", frappe.STANDARD_USERS)})

		test_blog = make_test_blog()
		with set_user("Guest"):
			self.assertRaises(
				frappe.ValidationError,
				add_comment,
				comment="Good comment with 10 chars",
				comment_email=some_system_user,
				comment_by="Good Tester",
				reference_doctype="Blog Post",
				reference_name=test_blog.name,
				route=test_blog.route,
			)

	def test_comment_access_control_follows_reference_document(self):
		from frappe.core.doctype.comment.comment import (
			get_permission_query_conditions,
			has_permission,
		)

		# Guest & Website User must never read Comment via DocPerm or permission hooks
		with set_user("Guest"):
			self.assertFalse(frappe.has_permission("Comment", "read"))
			self.assertEqual(get_permission_query_conditions("Guest"), "1=0")

		portal_email = "comment_portal_test@example.com"
		desk_a = "comment_desk_a@example.com"
		desk_b = "comment_desk_b@example.com"
		created_users = []

		if not frappe.db.exists("User", portal_email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": portal_email,
					"first_name": "PortalTester",
					"send_welcome_email": 0,
					"user_type": "Website User",
				}
			).insert(ignore_permissions=True)
			created_users.append(portal_email)

		for email, fname in ((desk_a, "DeskA"), (desk_b, "DeskB")):
			if not frappe.db.exists("User", email):
				u = frappe.get_doc(
					{
						"doctype": "User",
						"email": email,
						"first_name": fname,
						"send_welcome_email": 0,
						"user_type": "System User",
					}
				).insert(ignore_permissions=True)
				u.add_roles("Inbox User")
				created_users.append(email)

		# Create a private ToDo allocated to DeskB (unreadable by DeskA) and one allocated to DeskA
		todo_b = frappe.get_doc(
			{"doctype": "ToDo", "description": "Secret B task", "allocated_to": desk_b, "owner": desk_b}
		).insert(ignore_permissions=True)
		frappe.db.set_value("ToDo", todo_b.name, "owner", desk_b, update_modified=False)
		secret_comment = todo_b.add_comment("Comment", "Confidential B comment")
		frappe.db.set_value("Comment", secret_comment.name, "owner", desk_b, update_modified=False)
		secret_comment.reload()

		todo_a = frappe.get_doc(
			{"doctype": "ToDo", "description": "Own A task", "allocated_to": desk_a, "owner": desk_a}
		).insert(ignore_permissions=True)
		comment_on_a_by_b = todo_a.add_comment("Comment", "Colleague comment on A's task")
		frappe.db.set_value("Comment", comment_on_a_by_b.name, "owner", desk_b, update_modified=False)
		comment_on_a_by_b.reload()

		try:
			with set_user(portal_email):
				self.assertFalse(frappe.has_permission("Comment", "read"))
				self.assertFalse(has_permission(secret_comment, "read", portal_email))
				self.assertEqual(get_permission_query_conditions(portal_email), "1=0")

			with set_user(desk_a):
				# DeskA passes DocType-level read check (needed for scoped queries / notifications)
				self.assertTrue(frappe.has_permission("Comment", "read"))
				# DeskA cannot share/print/email/write/delete Comment
				for forbidden_ptype in ("write", "delete", "share", "print", "email"):
					self.assertFalse(frappe.has_permission("Comment", forbidden_ptype, doc=comment_on_a_by_b))
				# DeskA CANNOT read or list DeskB's secret comment
				self.assertFalse(frappe.has_permission("Comment", "read", doc=secret_comment))
				listed_secret = frappe.get_list(
					"Comment", filters={"name": secret_comment.name}, pluck="name"
				)
				self.assertEqual(listed_secret, [])
				# DeskA CAN read and list colleague's comment on DeskA's own readable ToDo
				self.assertTrue(frappe.has_permission("Comment", "read", doc=comment_on_a_by_b))
				listed_allowed = frappe.get_list(
					"Comment", filters={"name": comment_on_a_by_b.name}, pluck="name"
				)
				self.assertEqual(listed_allowed, [comment_on_a_by_b.name])
		finally:
			frappe.set_user("Administrator")
			for cname in (secret_comment.name, comment_on_a_by_b.name):
				frappe.delete_doc("Comment", cname, force=True, ignore_permissions=True)
			for tname in (todo_b.name, todo_a.name):
				frappe.delete_doc("ToDo", tname, force=True, ignore_permissions=True)
			for uemail in created_users:
				frappe.delete_doc("User", uemail, force=True, ignore_permissions=True)
