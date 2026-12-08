"""The daily 07:00 summary job became hourly; mark what the old job already sent so nothing goes twice."""

import frappe
from frappe.utils import add_days, now_datetime, today


def execute():
	if frappe.get_single("OEE Settings").last_summary_date:
		return
	# The old job mailed yesterday's summary at 07:00 today
	days_back = 1 if now_datetime().hour >= 7 else 2
	frappe.db.set_single_value("OEE Settings", "last_summary_date", add_days(today(), -days_back))
