import frappe


def make_shift(name, start, end, breaks=()):
	if frappe.db.exists("Shift Definition", name):
		frappe.delete_doc("Shift Definition", name, force=True)
	return frappe.get_doc(
		{
			"doctype": "Shift Definition",
			"shift_name": name,
			"start_time": start,
			"end_time": end,
			"breaks": [
				{"break_name": f"Break {i}", "from_time": f, "to_time": t} for i, (f, t) in enumerate(breaks)
			],
		}
	).insert()


def make_workstation(name, shift=None, ideal_cycle_time_sec=0):
	"""`shift`: the only Shift Definition left enabled, since every workstation runs every enabled shift."""
	if shift:
		frappe.db.set_value("Shift Definition", {"name": ("!=", shift)}, "disabled", 1)
		frappe.db.set_value("Shift Definition", shift, "disabled", 0)
	if frappe.db.exists("Workstation", name):
		frappe.db.delete("Downtime Entry", {"workstation": name})
		frappe.db.delete("OEE Log", {"workstation": name})
		frappe.delete_doc("Workstation", name, force=True)
	return frappe.get_doc(
		{
			"doctype": "Workstation",
			"workstation_name": name,
			"ideal_cycle_time_sec": ideal_cycle_time_sec,
		}
	).insert()


def make_reason(name, category="Breakdown", is_planned=0, legacy="Machine malfunction"):
	if not frappe.db.exists("Downtime Reason", name):
		frappe.get_doc(
			{
				"doctype": "Downtime Reason",
				"reason_name": name,
				"category": category,
				"is_planned": is_planned,
				"legacy_stop_reason": legacy,
			}
		).insert()
	return name


def make_entry(workstation, from_time, to_time=None, reason="_Test OEE Breakdown", **kwargs):
	return frappe.get_doc(
		{
			"doctype": "Downtime Entry",
			"workstation": workstation,
			"from_time": from_time,
			"to_time": to_time,
			"downtime_reason": reason,
			**kwargs,
		}
	).insert()


def make_running_job_card(workstation, started_at):
	"""A draft Job Card on `workstation` with a time log started at `started_at` and not ended.

	Built on the site's first company that has the standard Stores / WIP / Finished Goods
	warehouses, so it needs no ERPNext test records.
	"""
	company = next(
		c.name
		for c in frappe.get_all("Company", fields=["name", "abbr"], order_by="creation asc")
		if all(frappe.db.exists("Warehouse", f"{w} - {c.abbr}") for w in ("Stores", "Work In Progress", "Finished Goods"))
	)
	abbr = frappe.get_cached_value("Company", company, "abbr")
	for code in ("_Test OEE FG", "_Test OEE RM"):
		if not frappe.db.exists("Item", code):
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_group": "All Item Groups",
					"stock_uom": "Nos",
					"is_stock_item": 1,
					"valuation_rate": 10,
					# Required when India Compliance is installed
					"gst_hsn_code": frappe.db.exists("DocType", "GST HSN Code")
					and frappe.db.get_value("GST HSN Code", {}, "name"),
				}
			).insert()
	if not frappe.db.exists("Operation", "_Test OEE Operation"):
		frappe.get_doc({"doctype": "Operation", "name": "_Test OEE Operation"}).insert(set_name="_Test OEE Operation")

	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": "_Test OEE FG",
			"company": company,
			"quantity": 1,
			"with_operations": 1,
			"rm_cost_as_per": "Valuation Rate",
			"items": [{"item_code": "_Test OEE RM", "qty": 1, "rate": 10}],
			"operations": [{"operation": "_Test OEE Operation", "workstation": workstation, "time_in_mins": 1}],
		}
	).insert()
	bom.submit()
	wo = frappe.get_doc(
		{
			"doctype": "Work Order",
			"production_item": "_Test OEE FG",
			"bom_no": bom.name,
			"company": company,
			"qty": 10,
			"planned_start_date": started_at,
			"source_warehouse": f"Stores - {abbr}",
			"wip_warehouse": f"Work In Progress - {abbr}",
			"fg_warehouse": f"Finished Goods - {abbr}",
		}
	)
	wo.set_work_order_operations()
	wo.insert()
	wo.submit()

	jc = frappe.get_doc("Job Card", {"work_order": wo.name})
	jc.append("time_logs", {"from_time": started_at})
	jc.save()
	return jc
