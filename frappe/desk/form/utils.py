# Copyright (c) 2015, Frappe Technologies Pvt. Ltd. and Contributors
# License: MIT. See LICENSE

import json
from typing import TYPE_CHECKING

import frappe
import frappe.desk.form.load
import frappe.desk.form.meta
from frappe import _
from frappe.core.doctype.file.utils import extract_images_from_html
from frappe.desk.form.document_follow import follow_document
from frappe.query_builder.functions import IfNull

if TYPE_CHECKING:
	from frappe.core.doctype.comment.comment import Comment


@frappe.whitelist(methods=["DELETE", "POST"])
def remove_attach():
	"""remove attachment"""
	fid = frappe.form_dict.get("fid")
	frappe.delete_doc("File", fid)


def _validate_attachment_delete_permission(doc):
	if not doc.has_permission("write"):
		raise frappe.PermissionError

	if not doc.meta.protect_attached_files:
		return

	if doc.docstatus == 0:
		return

	if doc.docstatus in (1, 2) and doc.has_permission("delete"):
		return

	raise frappe.PermissionError


@frappe.whitelist(methods=["DELETE", "POST"])
def remove_attachments(dt: str | None = None, dn: str | None = None, file_ids=None):
	dt = dt or frappe.form_dict.get("dt")
	dn = dn or frappe.form_dict.get("dn")
	file_ids = file_ids or frappe.form_dict.get("file_ids") or "[]"
	file_ids = frappe.parse_json(file_ids)

	doc = frappe.get_doc(dt, dn)
	_validate_attachment_delete_permission(doc)

	files = {
		row.name: row
		for row in frappe.get_all(
			"File",
			fields=["name", "file_name", "attached_to_doctype", "attached_to_name"],
			filters={"name": ["in", file_ids]},
		)
	}

	deleted = []
	failed = []

	for file_id in file_ids:
		file_doc = files.get(file_id)
		if not file_doc:
			failed.append({"file_id": file_id, "file_name": None, "error": _("文件不存在")})
			continue

		if file_doc.attached_to_doctype != dt or file_doc.attached_to_name != str(dn):
			failed.append(
				{
					"file_id": file_id,
					"file_name": file_doc.file_name,
					"error": _("文件不属于当前文档"),
				}
			)
			continue

		try:
			frappe.delete_doc("File", file_id)
			deleted.append(file_id)
		except Exception:
			failed.append(
				{
					"file_id": file_id,
					"file_name": file_doc.file_name,
					"error": frappe.get_traceback(with_context=False).splitlines()[-1],
				}
			)

	return {"deleted": deleted, "failed": failed}


@frappe.whitelist(methods=["POST", "PUT"])
def add_comment(
	reference_doctype: str, reference_name: str, content: str, comment_email: str, comment_by: str
) -> "Comment":
	"""Allow logged user with permission to read document to add a comment"""
	reference_doc = frappe.get_doc(reference_doctype, reference_name)
	reference_doc.check_permission()

	comment = frappe.new_doc("Comment")
	comment.update(
		{
			"comment_type": "Comment",
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"comment_email": frappe.session.user,
			"comment_by": frappe.utils.get_fullname(),
			"content": extract_images_from_html(reference_doc, content, is_private=True),
		}
	)
	comment.insert(ignore_permissions=True)

	if frappe.get_cached_value("User", frappe.session.user, "follow_commented_documents"):
		follow_document(comment.reference_doctype, comment.reference_name, frappe.session.user)

	return comment


@frappe.whitelist()
def update_comment(name: str | int, content: str):
	"""allow only owner to update comment"""
	doc = frappe.get_doc("Comment", name)

	if frappe.session.user not in ["Administrator", doc.owner]:
		frappe.throw(_("Comment can only be edited by the owner"), frappe.PermissionError)

	if doc.reference_doctype and doc.reference_name:
		reference_doc = frappe.get_doc(doc.reference_doctype, doc.reference_name)
		reference_doc.check_permission()

		doc.content = extract_images_from_html(reference_doc, content, is_private=True)
	else:
		doc.content = content

	doc.save(ignore_permissions=True)


@frappe.whitelist()
def update_comment_publicity(name: str, publish: bool):
	doc = frappe.get_doc("Comment", name)
	if frappe.session.user != doc.owner and "System Manager" not in frappe.get_roles():
		frappe.throw(_("Comment publicity can only be updated by the original author or a System Manager."))

	doc.published = int(publish)
	doc.save(ignore_permissions=True)


@frappe.whitelist()
def get_next(
	doctype: str,
	value: str,
	prev: str | int,
	filters: dict | str | None = None,
	sort_order: str = "desc",
	sort_field: str = "modified",
):
	prev = int(prev)
	if not filters:
		filters = []
	if isinstance(filters, str):
		filters = json.loads(filters)

	table = frappe.qb.DocType(doctype)
	name_column = table.name
	current_sort_value = frappe.db.get_value(doctype, value, sort_field)
	fallback = _sort_field_fallback(doctype, sort_field)
	if fallback is not None:
		sort_column = IfNull(table[sort_field], fallback)
		if current_sort_value is None:
			current_sort_value = fallback
	else:
		sort_column = table[sort_field]

	is_ascending = sort_order.lower() == "asc"
	if prev == is_ascending:
		composite_condition = (sort_column < current_sort_value) | (
			(sort_column == current_sort_value) & (name_column < value)
		)
		order = frappe.qb.desc
	else:
		composite_condition = (sort_column > current_sort_value) | (
			(sort_column == current_sort_value) & (name_column > value)
		)
		order = frappe.qb.asc

	query = (
		frappe.qb.get_query(doctype, filters=filters, fields=["name"])
		.orderby(sort_column, order=order)
		.orderby(name_column, order=order)
		.where(composite_condition)
		.limit(1)
	)

	if res := query.run(as_list=True):
		return res[0][0]

	frappe.msgprint(_("No further records"))
	return None


def _sort_field_fallback(doctype: str, fieldname: str):
	if fieldname in ("name", "modified", "creation", "modified_by", "owner", "idx", "docstatus"):
		return None
	df = frappe.get_meta(doctype).get_field(fieldname)
	if df is None:
		return ""
	if df.fieldtype in ("Check", "Float", "Int", "Currency", "Percent"):
		return None
	if getattr(df, "not_nullable", False):
		return None
	if df.fieldtype in ("Date", "Datetime"):
		return "0001-01-01"
	if df.fieldtype == "Time":
		return "00:00:00"
	return ""


def get_pdf_link(doctype, docname, print_format="Standard", no_letterhead=0):
	return f"/api/method/frappe.utils.print_format.download_pdf?doctype={doctype}&name={docname}&format={print_format}&no_letterhead={no_letterhead}"
