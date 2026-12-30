# Copyright (c) 2019, Frappe Technologies and contributors
# License: MIT. See LICENSE
import json

import frappe
from frappe.database.schema import add_column
from frappe.desk.notifications import notify_mentions
from frappe.exceptions import ImplicitCommitError
from frappe.model.document import Document
from frappe.model.utils import is_virtual_doctype
from frappe.permissions import SYSTEM_USER_ROLE, get_doctypes_with_read, has_controller_permissions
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
		notify_mentions(
			self.reference_doctype,
			self.reference_name,
			self.content,
			source_doctype=self.doctype,
			source_name=self.name,
		)
		self.notify_change("add")

	def validate(self):
		if self.reference_doctype and self.reference_name and not self.reference_owner:
			self.reference_owner = frappe.db.get_value(
				self.reference_doctype, self.reference_name, "owner"
			)
		if self.reference_owner and not self.reference_owner_mail:
			self.reference_owner_mail = frappe.db.get_value("User", self.reference_owner, "email")
		if not self.comment_email:
			self.comment_email = frappe.session.user
		self.content = frappe.utils.sanitize_html(
			self.content, always_sanitize=True, disallowed_tags=["form", "input", "button"]
		)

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


MAX_COMMENT_CHAIN_DEPTH = 10
# a comment's reference can be another Comment, so read access comes from the real
# document at the end of the chain: Comment -> Comment -> ToDo checks read on the ToDo.
# a chain that never reaches a document is refused


def get_document_comments(
	reference_doctype: str,
	reference_name: str | int,
	fields: list[str],
	comment_types: list[str] | None = None,
	extra_filters: list | None = None,
	user: str | None = None,
	**kwargs,
) -> list[frappe._dict]:
	"""Read a document's comment rows, honouring the Comment `has_permission` hooks.

	The caller must have checked read on the document. Pass `user` to compose for someone
	other than the session user, as the follow digests do. Hooks decide per comment type and
	are handed the reference and the type only, so one reading any other field sees nothing.
	"""
	filters = [
		["reference_doctype", "=", reference_doctype],
		["reference_name", "=", reference_name],
		*(extra_filters or []),
	]

	if comment_types is None:
		comment_types = frappe.get_all("Comment", filters=filters, pluck="comment_type", distinct=True)

	def permitted(comment_type: str) -> bool:
		probe = frappe._dict(
			doctype="Comment",
			name=None,
			reference_doctype=reference_doctype,
			reference_name=reference_name,
			comment_type=comment_type,
		)
		return has_controller_permissions(probe, "read", user=user)

	if not (allowed := [comment_type for comment_type in comment_types if permitted(comment_type)]):
		return []

	filters.append(["comment_type", "in", allowed])
	return frappe.get_all("Comment", fields=fields, filters=filters, **kwargs)


def update_comment_in_doc(doc):
	"""Record `doc` in the parent's `_comments`, a JSON list of `{"name": ...}` that only
	feeds the list view comment count.

	Only user created Communication or Comment of type Comment are saved.
	"""

	# only comments get updates, not likes, assignments etc.
	if doc.doctype == "Comment" and doc.comment_type != "Comment":
		return

	if doc.reference_doctype and doc.reference_name and doc.content:
		_comments = get_comments_from_parent(doc)
		if any(c.get("name") == doc.name for c in _comments):
			return

		_comments.append({"name": doc.name})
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

	# entries written before this carried the comment text; drop everything but the name
	_comments = [{"name": c["name"]} for c in _comments[-100:] if c.get("name")]

	try:
		frappe.db.set_value(
			reference_doctype, reference_name, "_comments", json.dumps(_comments), update_modified=False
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


def has_permission(doc=None, ptype="read", user=None, debug=False) -> bool:
	user = user or frappe.session.user
	if user == "Administrator":
		return True

	roles = set(frappe.get_roles(user))
	if SYSTEM_USER_ROLE not in roles:
		return False

	if ptype and ptype not in ("read", "select"):
		if "System Manager" in roles:
			return True
		if "Website Manager" not in roles:
			return False

	if not doc:
		return True
	if isinstance(doc, str):
		doc = frappe.get_doc("Comment", doc)

	reference_doctype, reference_name = doc.reference_doctype, doc.reference_name
	seen = {doc.name}
	for _ in range(MAX_COMMENT_CHAIN_DEPTH):
		if not reference_doctype:
			return not reference_name
		if reference_doctype != "Comment":
			if not frappe.db.exists("DocType", reference_doctype):
				return False
			meta = frappe.get_meta(reference_doctype)
			if meta.istable:
				return False
			if meta.issingle:
				return frappe.has_permission(reference_doctype, "read", user=user, debug=debug)
			if not reference_name or (
				not is_virtual_doctype(reference_doctype) and not frappe.db.exists(reference_doctype, reference_name)
			):
				return False
			return frappe.has_permission(
				reference_doctype, "read", doc=reference_name, user=user, debug=debug
			)

		if not reference_name or reference_name in seen:
			return False
		seen.add(reference_name)
		reference = frappe.db.get_value("Comment", reference_name, ["reference_doctype", "reference_name"])
		if reference is None:
			return False
		reference_doctype, reference_name = reference

	return False


def get_permission_query_conditions(user: str | None = None) -> str:
	from frappe.model.db_query import DatabaseQuery

	user = user or frappe.session.user
	if user == "Administrator":
		return ""

	roles = set(frappe.get_roles(user))
	if SYSTEM_USER_ROLE not in roles:
		return "1=0"

	unreferenced = (
		"(COALESCE(`tabComment`.`reference_doctype`, '') = '' "
		"AND COALESCE(`tabComment`.`reference_name`, '') = '')"
	)

	if getattr(frappe.local, "_building_comment_perm_conditions", False):
		return unreferenced

	frappe.local._building_comment_perm_conditions = True
	try:
		ref_doctypes = _get_comment_reference_doctypes()
		if not ref_doctypes:
			return unreferenced

		readable_by_role = set(get_doctypes_with_read(user))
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
					when_clauses.append(f"WHEN {escaped_dt} THEN 1=1")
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
			return unreferenced

		return f"({unreferenced} OR (CASE `tabComment`.`reference_doctype` {' '.join(when_clauses)} ELSE 1=0 END))"
	finally:
		frappe.local._building_comment_perm_conditions = False
