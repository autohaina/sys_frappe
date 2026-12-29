# Copyright (c) 2019, Frappe Technologies and contributors
# License: MIT. See LICENSE
import json

import frappe
from frappe.database.schema import add_column
from frappe.desk.notifications import notify_mentions
from frappe.exceptions import ImplicitCommitError
from frappe.model.document import Document
from frappe.model.utils import is_virtual_doctype
from frappe.website.utils import clear_cache


class Comment(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		comment_by: DF.Data | None
		comment_email: DF.Data | None
		comment_type: DF.Literal["Comment", "Like", "Info", "Label", "Workflow", "Created", "Submitted", "Cancelled", "Updated", "Deleted", "Assigned", "Assignment Completed", "Attachment", "Attachment Removed", "Shared", "Unshared", "Bot", "Relinked", "Edit"]
		content: DF.HTMLEditor | None
		ip_address: DF.Data | None
		published: DF.Check
		reference_doctype: DF.Link | None
		reference_name: DF.DynamicLink | None
		reference_owner: DF.Link | None
		reference_owner_mail: DF.Data | None
		seen: DF.Check
		subject: DF.Text | None
	# end: auto-generated types

	no_feed_on_delete = True

	def after_insert(self):
		if self.reference_doctype:
			cached_doctypes = frappe.cache.get_value(COMMENT_REFERENCE_DOCTYPES_CACHE_KEY)
			if isinstance(cached_doctypes, list) and self.reference_doctype not in cached_doctypes:
				frappe.cache.delete_value(COMMENT_REFERENCE_DOCTYPES_CACHE_KEY)
		notify_mentions(self.reference_doctype, self.reference_name, self.content)
		self.notify_change("add")

	def validate(self):
		if not self.reference_owner:
			self.reference_owner = frappe.db.get_value(
				self.reference_doctype, self.reference_name, "owner"
			)
		if not self.reference_owner_mail:
			self.reference_owner_mail = frappe.db.get_value("User", self.reference_owner, "email")
		if not self.comment_email:
			self.comment_email = frappe.session.user
		self.content = frappe.utils.sanitize_html(self.content, always_sanitize=True)

	def on_update(self):
		update_comment_in_doc(self)
		if not self.is_new():
			self.notify_change("update")

	def on_trash(self):
		self.remove_comment_from_cache()
		self.notify_change("delete")

	def notify_change(self, action):
		key_map = {
			"Like": "like_logs",
			"Assigned": "assignment_logs",
			"Assignment Completed": "assignment_logs",
			"Comment": "comments",
			"Attachment": "attachment_logs",
			"Attachment Removed": "attachment_logs",
		}
		key = key_map.get(self.comment_type)
		if not key:
			return

		frappe.publish_realtime(
			"docinfo_update",
			{"doc": self.as_dict(), "key": key, "action": action},
			doctype=self.reference_doctype,
			docname=self.reference_name,
			after_commit=True,
		)

	def remove_comment_from_cache(self):
		_comments = get_comments_from_parent(self)
		for c in list(_comments):
			if c.get("name") == self.name:
				_comments.remove(c)

		update_comments_in_parent(self.reference_doctype, self.reference_name, _comments)


def on_doctype_update():
	frappe.db.add_index("Comment", ["reference_doctype", "reference_name"])


def update_comment_in_doc(doc):
	"""Updates `_comments` (JSON) property in parent Document.
	Creates a column `_comments` if property does not exist.

	Only user created Communication or Comment of type Comment are saved.

	`_comments` format

	        {
	                "comment": [String],
	                "by": [user],
	                "name": [Comment Document name]
	        }"""

	# only comments get updates, not likes, assignments etc.
	if doc.doctype == "Comment" and doc.comment_type != "Comment":
		return

	def get_truncated(content):
		return (content[:97] + "...") if len(content) > 100 else content

	if doc.reference_doctype and doc.reference_name and doc.content:
		_comments = get_comments_from_parent(doc)

		updated = False
		for c in _comments:
			if c.get("name") == doc.name:
				c["comment"] = get_truncated(doc.content)
				updated = True

		if not updated:
			_comments.append(
				{
					"comment": get_truncated(doc.content),
					# "comment_email" for Comment and "sender" for Communication
					"by": getattr(doc, "comment_email", None) or getattr(doc, "sender", None) or doc.owner,
					"name": doc.name,
				}
			)

		update_comments_in_parent(doc.reference_doctype, doc.reference_name, _comments)


def get_comments_from_parent(doc):
	"""
	get the list of comments cached in the document record in the column
	`_comments`
	"""
	try:
		if is_virtual_doctype(doc.reference_doctype):
			_comments = "[]"
		else:
			_comments = frappe.db.get_value(doc.reference_doctype, doc.reference_name, "_comments") or "[]"

	except Exception as e:
		if frappe.db.is_missing_table_or_column(e):
			_comments = "[]"

		else:
			raise

	try:
		return json.loads(_comments)
	except ValueError:
		return []


def update_comments_in_parent(reference_doctype, reference_name, _comments):
	"""Updates `_comments` property in parent Document with given dict.

	:param _comments: Dict of comments."""
	if (
		not reference_doctype
		or not reference_name
		or frappe.db.get_value("DocType", reference_doctype, "issingle")
		or is_virtual_doctype(reference_doctype)
	):
		return

	try:
		# use sql, so that we do not mess with the timestamp
		frappe.db.sql(
			f"""update `tab{reference_doctype}` set `_comments`=%s where name=%s""",  # nosec
			(json.dumps(_comments[-100:]), reference_name),
		)

	except Exception as e:
		if frappe.db.is_missing_column(e) and getattr(frappe.local, "request", None):
			pass
		elif frappe.db.is_data_too_long(e):
			raise frappe.DataTooLongException
		else:
			raise
	else:
		if frappe.flags.in_patch:
			return

		# Clear route cache
		if route := frappe.get_cached_value(reference_doctype, reference_name, "route"):
			clear_cache(route)


COMMENT_REFERENCE_DOCTYPES_CACHE_KEY = "comment_reference_doctypes"


def _get_comment_reference_doctypes() -> list[str]:
	def _load() -> list[str]:
		rows = frappe.db.sql(
			"""
			SELECT DISTINCT `reference_doctype`
			FROM `tabComment`
			WHERE `reference_doctype` IS NOT NULL AND `reference_doctype` != ''
			"""
		)
		return [r[0] for r in rows if r and r[0]]

	return frappe.cache.get_value(COMMENT_REFERENCE_DOCTYPES_CACHE_KEY, generator=_load) or []


def _can_read_reference_doc(ref_doctype: str | None, ref_name: str | None, user: str) -> bool:
	if not ref_doctype or ref_doctype == "Comment":
		return False
	if not frappe.db.exists("DocType", ref_doctype):
		return False

	meta = frappe.get_meta(ref_doctype)
	if meta.istable:
		return False
	if meta.issingle:
		return bool(frappe.has_permission(ref_doctype, "read", user=user))

	if not ref_name:
		return False
	if not is_virtual_doctype(ref_doctype) and not frappe.db.exists(ref_doctype, ref_name):
		return False
	return bool(frappe.has_permission(ref_doctype, "read", doc=ref_name, user=user))


def has_permission(doc=None, ptype: str | None = "read", user: str | None = None) -> bool:
	from frappe.permissions import SYSTEM_USER_ROLE

	user = user or frappe.session.user
	if user == "Administrator":
		return True

	roles = set(frappe.get_roles(user))
	if "System Manager" in roles:
		return True

	ptype = ptype or "read"
	if SYSTEM_USER_ROLE not in roles:
		return False

	if ptype not in ("read", "select"):
		if "Website Manager" not in roles:
			return False
		if not doc:
			return True
		if isinstance(doc, str):
			doc = frappe.get_doc("Comment", doc)
		return doc.get("owner") == user or _can_read_reference_doc(
			doc.get("reference_doctype"), doc.get("reference_name"), user
		)

	if not doc:
		return True

	if isinstance(doc, str):
		doc = frappe.get_doc("Comment", doc)

	if doc.get("owner") == user:
		return True

	return _can_read_reference_doc(doc.get("reference_doctype"), doc.get("reference_name"), user)


def get_permission_query_conditions(user: str | None = None) -> str:
	from frappe.model.db_query import DatabaseQuery
	from frappe.permissions import SYSTEM_USER_ROLE, get_doctypes_with_read

	user = user or frappe.session.user
	if user == "Administrator":
		return ""

	roles = set(frappe.get_roles(user))
	if "System Manager" in roles:
		return ""

	if SYSTEM_USER_ROLE not in roles:
		return "1=0"

	escaped_user = frappe.db.escape(user, percent=False)
	owner_condition = f"`tabComment`.`owner` = {escaped_user}"

	if getattr(frappe.local, "_building_comment_perm_conditions", False):
		return owner_condition

	frappe.local._building_comment_perm_conditions = True
	try:
		ref_doctypes = _get_comment_reference_doctypes()
		if not ref_doctypes:
			return owner_condition

		readable_by_role = set(get_doctypes_with_read())
		shared_doctypes = set(frappe.share.get_shared_doctypes(user))
		candidate_doctypes = readable_by_role | shared_doctypes

		when_clauses = []
		for dt in ref_doctypes:
			if not dt or dt == "Comment" or dt not in candidate_doctypes:
				continue
			if not frappe.db.exists("DocType", dt):
				continue

			meta = frappe.get_meta(dt)
			if meta.istable or is_virtual_doctype(dt):
				continue

			escaped_dt = frappe.db.escape(dt, percent=False)
			if meta.issingle:
				if frappe.has_permission(dt, "read", user=user):
					when_clauses.append(f"WHEN {escaped_dt} THEN 1")
				continue

			if dt in readable_by_role:
				try:
					dq = DatabaseQuery(dt, user=user)
					cond = dq.build_match_conditions(as_condition=True)
				except frappe.PermissionError:
					continue

				if cond and not getattr(dq, "shared", None) and dt in shared_doctypes:
					shared_names = frappe.share.get_shared(dt, user)
					if shared_names:
						escaped_names = ", ".join(frappe.db.escape(n, percent=False) for n in shared_names)
						cond = f"(({cond}) OR (`tab{dt}`.`name` IN ({escaped_names})))"

				where_part = f" AND ({cond})" if cond else ""
				when_clauses.append(
					f"WHEN {escaped_dt} THEN EXISTS ("
					f"SELECT 1 FROM `tab{dt}` WHERE `tab{dt}`.`name` = `tabComment`.`reference_name`{where_part}"
					f")"
				)
			elif dt in shared_doctypes:
				shared_names = frappe.share.get_shared(dt, user)
				if shared_names:
					escaped_names = ", ".join(frappe.db.escape(n, percent=False) for n in shared_names)
					when_clauses.append(
						f"WHEN {escaped_dt} THEN `tabComment`.`reference_name` IN ({escaped_names})"
					)

		if not when_clauses:
			return owner_condition

		return f"({owner_condition} OR (CASE `tabComment`.`reference_doctype` {' '.join(when_clauses)} ELSE 0 END))"
	finally:
		frappe.local._building_comment_perm_conditions = False
