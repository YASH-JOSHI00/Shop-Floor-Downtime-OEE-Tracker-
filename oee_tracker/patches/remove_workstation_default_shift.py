"""Workstations no longer have their own Default Shift: every machine runs every enabled shift.
Remove the custom field left behind on existing sites."""

import frappe


def execute():
	name = frappe.db.exists("Custom Field", {"dt": "Workstation", "fieldname": "default_shift"})
	if name:
		frappe.delete_doc("Custom Field", name, force=True, ignore_permissions=True)
	frappe.clear_cache(doctype="Workstation")
