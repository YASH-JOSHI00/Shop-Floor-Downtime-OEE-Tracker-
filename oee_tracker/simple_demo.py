"""Simple demo: 5 Work Orders on one shirt line, enough to read every report and screen.

	bench --site <site> execute oee_tracker.simple_demo.create_simple_demo
	bench --site <site> execute oee_tracker.simple_demo.delete_simple_demo

Line (BOM routing): Cutting -> Stitching -> Overlocking -> Pressing, one machine each.

	WO 1-4  the four shifts before the current one (Day, Night, Day, Night): a full cycle each:
	        material transfer, a few machine stops, Job Cards submitted in sequence,
	        Manufacture entry, Work Order closed, OEE Logs built
	WO 5    the shift running right now: Cutting is running, Stitching is stopped (breakdown),
	        Overlocking and Pressing have not started, so the Shop Floor page shows live state

Every number is fixed (no randomness), so the reports can be checked by hand.
Masters (Workstations, Shift Definitions, Downtime Reasons, Items, BOM) are kept on delete.
"""

from datetime import datetime, timedelta

import frappe
from frappe.utils import add_days, getdate, now_datetime, today

from oee_tracker.demo import (
	FG_ITEM,
	ITEM_PREFIX,
	RAW_MATERIALS,
	Stop,
	add_downtime,
	cancel_and_delete,
	create_masters,
	log,
	post_at,
)
from oee_tracker.shift import ShiftWindow, get_shift_window

ROUTING = ["Cutting", "Stitching", "Overlocking", "Pressing"]
# Ideal seconds per shirt: a balanced line, Stitching is the slowest step
MACHINES = {
	"Cutting": ("CM-01 Cutting Machine", 42),
	"Stitching": ("SL-01 Stitching Line", 45),
	"Overlocking": ("OL-01 Overlock Machine", 44),
	"Pressing": ("SP-01 Steam Press", 43),
}

# The four finished shifts, oldest first. Stops are (operation, reason, minutes after shift start,
# duration in minutes). Scrap is shirts rejected at each step; each step processes what the step
# before it passed on. Night shifts have more breakdowns, so Shift Comparison shows a difference.
FINISHED_SHIFTS = [
	{
		"qty": 750,
		"scrap": {"Cutting": 4, "Stitching": 10, "Overlocking": 4, "Pressing": 2},
		"stops": [
			("Cutting", "Setup / Changeover", 0, 20),
			("Stitching", "Machine Breakdown", 120, 40),
			("Overlocking", "Waiting for Material", 420, 20),
		],
	},
	{
		"qty": 680,
		"scrap": {"Cutting": 5, "Stitching": 15, "Overlocking": 6, "Pressing": 4},
		"stops": [
			("Cutting", "Operator Not Available", 60, 30),
			("Stitching", "Machine Breakdown", 300, 50),
			("Pressing", "Power Cut", 420, 20),
			("Overlocking", "Quality Issue", 540, 15),
		],
	},
	{
		"qty": 760,
		"scrap": {"Cutting": 3, "Stitching": 8, "Overlocking": 3, "Pressing": 1},
		"stops": [
			("Stitching", "Planned Maintenance", 0, 30),  # planned: does not lower Availability
			("Overlocking", "Machine Breakdown", 180, 30),
			("Pressing", "Setup / Changeover", 360, 15),
		],
	},
	{
		"qty": 670,
		"scrap": {"Cutting": 6, "Stitching": 14, "Overlocking": 5, "Pressing": 3},
		"stops": [
			("Stitching", "Machine Breakdown", 120, 45),
			("Cutting", "Waiting for Material", 360, 40),
			("Stitching", "Operator Error", 480, 15),
		],
	},
]

# The running shift: Cutting cut this many shirts in its first 3 hours and is still cutting;
# Stitching broke down this many minutes ago and is still stopped.
RUNNING_CUT_QTY = 250
RUNNING_STOP = ("Stitching", "Machine Breakdown", 40)
RUNNING_QTY = 750


def create_simple_demo(company: str | None = None):
	frappe.only_for("System Manager")
	if frappe.db.exists("Work Order", {"production_item": FG_ITEM, "docstatus": ("<", 2)}):
		frappe.throw("Demo Work Orders already exist. Run oee_tracker.simple_demo.delete_simple_demo first.")

	ctx = get_context(company)
	finished, running = get_windows()

	log("1. Masters: workstations, items, BOM (kept if they already exist)")
	ensure_masters(ctx)

	log("2. Opening stock of fabric and buttons")
	opening = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Material Receipt",
			"purpose": "Material Receipt",
			"company": ctx.company,
			"set_posting_time": 1,
			"posting_date": finished[0].start.date(),
			"posting_time": (finished[0].start - timedelta(minutes=30)).strftime("%H:%M:%S"),
			"remarks": "OEE demo: opening stock of raw materials",
			"items": [
				{"item_code": code, "qty": qty * 5000, "t_warehouse": ctx.stores, "basic_rate": rate}
				for code, _n, _u, qty, rate, _h in RAW_MATERIALS
			],
		}
	).insert()
	opening.submit()

	for idx, (window, plan) in enumerate(zip(finished, FINISHED_SHIFTS, strict=True), start=1):
		log(f"3. Work Order {idx}: {window.shift_date} {window.shift}")
		run_finished_shift(ctx, window, plan)
		frappe.db.commit()

	if running:
		log(f"4. Work Order 5: {running.shift_date} {running.shift} (running now)")
		run_current_shift(ctx, running)

	log("5. OEE Logs for the four finished shifts")
	workstations = [ws for ws, _sec in MACHINES.values()]
	build_logs(finished, workstations)
	frappe.db.commit()
	print_summary(finished, workstations)


def get_context(company=None):
	company = (
		company
		or frappe.db.get_value("BOM", {"item": FG_ITEM, "is_default": 1, "docstatus": 1}, "company")
		or frappe.defaults.get_global_default("company")
	)
	abbr = frappe.get_cached_value("Company", company, "abbr")
	return frappe._dict(
		company=company,
		stores=f"Stores - {abbr}",
		wip=f"Work In Progress - {abbr}",
		fg=f"Finished Goods - {abbr}",
	)


def get_windows() -> tuple[list[ShiftWindow], ShiftWindow | None]:
	"""The four shifts that ended last, and the shift running now (if any)."""
	now = now_datetime()
	shifts = frappe.get_all("Shift Definition", filters={"disabled": 0}, pluck="name")
	if not shifts:
		frappe.throw("Enable at least one Shift Definition first.")
	windows = sorted(
		(get_shift_window(shift, add_days(today(), -offset)) for shift in shifts for offset in range(5)),
		key=lambda w: w.start,
	)
	finished = [w for w in windows if w.end <= now][-4:]
	running = next((w for w in windows if w.start <= now < w.end), None)
	return finished, running


def ensure_masters(ctx):
	bom = frappe.db.get_value("BOM", {"item": FG_ITEM, "is_default": 1, "docstatus": 1, "company": ctx.company})
	if not bom:
		create_masters(ctx, lines=["A"])
		bom = ctx.boms["A"]
	ctx.bom = bom
	for operation in ROUTING:
		workstation, ideal_sec = MACHINES[operation]
		frappe.db.set_value("Workstation", workstation, "ideal_cycle_time_sec", ideal_sec)


def make_work_order(ctx, window, qty):
	from erpnext.manufacturing.doctype.work_order.work_order import make_stock_entry

	wo = frappe.get_doc(
		{
			"doctype": "Work Order",
			"production_item": FG_ITEM,
			"bom_no": ctx.bom,
			"company": ctx.company,
			"qty": qty,
			"planned_start_date": window.start,
			"source_warehouse": ctx.stores,
			"wip_warehouse": ctx.wip,
			"fg_warehouse": ctx.fg,
			"transfer_material_against": "Work Order",
		}
	)
	wo.set_work_order_operations()
	wo.insert()
	wo.submit()

	transfer = frappe.get_doc(make_stock_entry(wo.name, "Material Transfer for Manufacture", qty))
	post_at(transfer, window.start)
	transfer.remarks = f"OEE demo: material issue for {wo.name}"
	transfer.insert()
	transfer.submit()

	job_cards = {
		jc.operation: jc.name
		for jc in frappe.get_all("Job Card", filters={"work_order": wo.name}, fields=["name", "operation"])
	}
	return wo, job_cards


def run_finished_shift(ctx, window: ShiftWindow, plan):
	from erpnext.manufacturing.doctype.work_order.work_order import close_work_order, make_stock_entry

	wo, job_cards = make_work_order(ctx, window, plan["qty"])
	at = lambda minutes: window.start + timedelta(minutes=minutes)  # noqa: E731

	for op, reason, start, minutes in plan["stops"]:
		add_downtime(MACHINES[op][0], Stop(at(start), at(start + minutes), reason), job_cards[op], wo.name)

	# Every machine works the whole shift; each step processes what the step before passed on
	available = plan["qty"]
	for op in ROUTING:
		scrap = plan["scrap"][op]
		good = available - scrap
		jc = frappe.get_doc("Job Card", job_cards[op])
		jc.time_logs = []
		jc.append("time_logs", {"from_time": window.start, "to_time": window.end, "completed_qty": good})
		jc.pending_qty = max(jc.for_quantity - good - scrap, 0)
		jc.remarks = f"OEE demo: {op}, {window.shift_date} {window.shift}"
		jc.save()
		jc.submit()
		available = good

	manufacture = frappe.get_doc(make_stock_entry(wo.name, "Manufacture", available))
	post_at(manufacture, window.end)
	manufacture.remarks = f"OEE demo: shirts finished for {wo.name}"
	manufacture.insert()
	manufacture.submit()

	wo.reload()
	if wo.status not in ("Completed", "Closed"):
		close_work_order(wo.name, "Closed")


def run_current_shift(ctx, window: ShiftWindow):
	now = now_datetime().replace(microsecond=0)
	wo, job_cards = make_work_order(ctx, window, RUNNING_QTY)

	# Cutting: one finished time log, then a time log still open -> "Running" on the Shop Floor
	cut_until = min(window.start + timedelta(hours=3), now - timedelta(minutes=5))
	jc = frappe.get_doc("Job Card", job_cards["Cutting"])
	jc.time_logs = []
	jc.append("time_logs", {"from_time": window.start, "to_time": cut_until, "completed_qty": RUNNING_CUT_QTY})
	jc.append("time_logs", {"from_time": cut_until})
	jc.remarks = "OEE demo: cutting in progress"
	jc.save()

	# Stitching: an open stop linked to its Job Card -> "Stopped" on the Shop Floor, and a long-stop
	# alert once it is open longer than OEE Settings' alert threshold
	op, reason, minutes_ago = RUNNING_STOP
	add_downtime(
		MACHINES[op][0],
		Stop(now - timedelta(minutes=minutes_ago), None, reason, "Demo: machine is stopped right now"),
		job_cards[op],
		wo.name,
	)
	frappe.db.commit()


def build_logs(windows: list[ShiftWindow], workstations: list[str]):
	"""Same as oee_tracker.oee.build_for_date, limited to the demo's shifts and machines."""
	from oee_tracker.oee import compute_oee

	for window in windows:
		for workstation in workstations:
			result = compute_oee(workstation, window)
			existing = frappe.db.get_value(
				"OEE Log",
				{"workstation": workstation, "posting_date": window.shift_date, "shift": window.shift},
			)
			doc = frappe.get_doc("OEE Log", existing) if existing else frappe.new_doc("OEE Log")
			doc.update(result)
			doc.flags.ignore_permissions = True
			doc.save()


def print_summary(windows, workstations):
	log("\nOEE Logs  (Availability x Performance x Quality = OEE)")
	for window in windows:
		for row in frappe.get_all(
			"OEE Log",
			filters={"posting_date": window.shift_date, "shift": window.shift, "workstation": ("in", workstations)},
			fields=["workstation", "availability", "performance", "quality", "oee", "downtime_count"],
			order_by="workstation asc",
		):
			log(
				f"  {window.shift_date} {window.shift:14} {row.workstation:24} "
				f"A {row.availability:5.1f}  P {row.performance:5.1f}  Q {row.quality:5.1f}  "
				f"OEE {row.oee:5.1f}  stops {row.downtime_count}"
			)


def delete_simple_demo():
	"""Cancel and delete the demo's transactions. Masters stay."""
	frappe.only_for("System Manager")
	workstations = [ws for ws, _sec in MACHINES.values()]
	items = frappe.get_all("Item", filters={"name": ("like", f"{ITEM_PREFIX}-%")}, pluck="name") or [""]
	work_orders = frappe.get_all(
		"Work Order", filters={"production_item": ("in", items)}, pluck="name", order_by="creation desc"
	)

	frappe.db.delete("OEE Log", {"workstation": ("in", workstations)})
	frappe.db.delete("Downtime Entry", {"workstation": ("in", workstations)})

	or_filters = {"remarks": ("like", "OEE demo:%")}
	if work_orders:
		or_filters["work_order"] = ("in", work_orders)
	stock_entries = frappe.get_all(
		"Stock Entry",
		filters={"docstatus": ("<", 2)},
		or_filters=or_filters,
		pluck="name",
		order_by="posting_date desc, posting_time desc, creation desc",
	)
	log(f"Cancelling {len(stock_entries)} stock entries")
	for name in stock_entries:
		cancel_and_delete("Stock Entry", name)

	job_cards = frappe.get_all(
		"Job Card", filters={"work_order": ("in", work_orders or [""])}, pluck="name", order_by="creation desc"
	)
	log(f"Cancelling {len(job_cards)} job cards and {len(work_orders)} work orders")
	for name in job_cards:
		cancel_and_delete("Job Card", name)
	for name in work_orders:
		cancel_and_delete("Work Order", name)

	frappe.db.commit()
	log("Demo transactions deleted. Masters kept.")
