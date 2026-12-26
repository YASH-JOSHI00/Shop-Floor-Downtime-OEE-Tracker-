"""Small demo that shows every OEE Tracker feature on one T-shirt line.

	bench --site <site> execute oee_tracker.demo.create_demo
	bench --site <site> execute oee_tracker.demo.delete_demo

Line: Cutting -> Stitching -> Packing, one machine each, plus a spare machine with no work.
Uses the site's enabled Shift Definitions (creates a Day/Night pair only if there are none).

What you get
	Last 4 finished shifts  one Work Order each. Job Cards run in sequence with time logs, good
	                        qty and process loss, then submitted. Machine stops of every kind:
	                        unplanned (Breakdown, Power Cut, Material), planned (Maintenance,
	                        does not lower Availability), and one stop that crosses a shift change
	                        (the app splits it in two). OEE Logs are built for those shifts.
	Current shift           the Shop Floor page shows every Job Card state:
	                          Stopped      Stitching, breakdown 45 min ago (Job Card put On Hold,
	                                       long-stop alert due on the next hourly run)
	                          Running      Cutting, started 20 min ago
	                          Paused       Cutting, paused by hand
	                          To Submit    Cutting, full qty done, not submitted
	                          Not Started  Packing
	Flags                   Stitching beats its ideal speed in one shift (Performance > 100%);
	                        the spare machine has no production and no Ideal Cycle Time.

Every number is fixed, so the reports can be checked by hand. Nothing outside the demo is changed
except creating Day/Night shifts when the site has no enabled shift.
"""

from datetime import datetime, timedelta

import frappe
from frappe.utils import add_days, getdate, now_datetime

from oee_tracker.shift import ShiftWindow, find_shift_window, get_shift_window

PREFIX = "OEE-DEMO"
PLANT_FLOOR = "OEE Demo Floor"
FG_ITEM = f"{PREFIX}-TSHIRT"
RM_ITEM = f"{PREFIX}-FABRIC"

# operation: (workstation, ideal seconds per unit)
LINE = {
	"OEE Demo Cutting": (f"{PREFIX} Cutting", 50),
	"OEE Demo Stitching": (f"{PREFIX} Stitching", 60),
	"OEE Demo Packing": (f"{PREFIX} Packing", 55),
}
SPARE = f"{PREFIX} Spare Machine"  # no Ideal Cycle Time, no work: flagged "no production"
ROUTING = list(LINE)
WORKSTATIONS = [ws for ws, _sec in LINE.values()] + [SPARE]


def ws(operation):
	return LINE[operation][0]


# The four finished shifts, oldest first.
# loss: units rejected at each operation (each operation gets what the one before passed on).
# stops: (operation, reason, minutes after shift start, duration minutes, remarks)
#        a negative start counts back from the shift end.
FINISHED_SHIFTS = [
	{
		"qty": 600,
		"loss": {"OEE Demo Cutting": 5, "OEE Demo Stitching": 12, "OEE Demo Packing": 3},
		"stops": [
			("OEE Demo Cutting", "Planned Maintenance", 0, 30, "Weekly preventive maintenance"),
			("OEE Demo Stitching", "Machine Breakdown", 100, 55, "Needle bar jammed"),
			("OEE Demo Packing", "Waiting for Material", 300, 25, "Cartons late from store"),
		],
	},
	{
		"qty": 560,
		"loss": {"OEE Demo Cutting": 6, "OEE Demo Stitching": 18, "OEE Demo Packing": 4},
		"stops": [
			("OEE Demo Stitching", "Machine Breakdown", 90, 70, "Motor overheated"),
			("OEE Demo Cutting", "Power Cut", 240, 20, None),
			# Run time shrinks below the ideal time of what was made: Performance > 100% is flagged
			("OEE Demo Stitching", "Operator Not Available", 400, 45, None),
			# Crosses into the next shift: the app splits it at the shift change
			("OEE Demo Packing", "Machine Breakdown", -20, 50, "Sealer heater failed"),
		],
	},
	{
		"qty": 620,
		"loss": {"OEE Demo Cutting": 3, "OEE Demo Stitching": 8, "OEE Demo Packing": 2},
		"stops": [
			("OEE Demo Stitching", "Setup / Changeover", 0, 25, "Thread colour change"),
			("OEE Demo Cutting", "Quality Issue", 300, 15, "Fabric shade variation"),
		],
	},
	{
		"qty": 580,
		"loss": {"OEE Demo Cutting": 4, "OEE Demo Stitching": 15, "OEE Demo Packing": 3},
		"stops": [
			("OEE Demo Stitching", "Machine Breakdown", 120, 45, "Bobbin case broken"),
			("OEE Demo Packing", "Power Cut", 360, 20, None),
			("OEE Demo Cutting", "Waiting for Material", 480, 35, "Fabric roll not issued"),
		],
	},
]


# ---------------------------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------------------------


def create_demo(company: str | None = None):
	frappe.only_for("System Manager")
	if frappe.db.exists("Workstation", ws("OEE Demo Cutting")):
		frappe.throw("Demo data already exists. Run oee_tracker.demo.delete_demo first.")

	company = (
		company or frappe.defaults.get_global_default("company") or frappe.get_all("Company", pluck="name")[0]
	)
	ctx = frappe._dict(company=company, now=now_datetime().replace(microsecond=0))

	log("1. Masters: plant floor, operations, workstations, items, BOM")
	ensure_shifts()
	create_masters(ctx)

	current = find_shift_window(ws("OEE Demo Cutting"), ctx.now)
	if not current:
		frappe.throw("No shift is running right now; enable shifts that cover the whole day.")
	finished = previous_windows(current, len(FINISHED_SHIFTS))

	log("2. Finished shifts: work orders, job cards, machine stops")
	for window, plan in zip(finished, FINISHED_SHIFTS, strict=True):
		run_finished_shift(ctx, window, plan)
		log(f"   {window.shift} {window.shift_date} done")

	log("3. Current shift: live Job Card states for the Shop Floor page")
	run_current_shift(ctx, current)
	frappe.db.commit()

	log("4. OEE Logs for the finished shifts")
	from oee_tracker.oee import build_for_range

	build_for_range(finished[0].shift_date, getdate(ctx.now), WORKSTATIONS)
	# The day's earlier shifts had no demo work: drop their empty logs
	frappe.db.delete("OEE Log", {"workstation": ("in", WORKSTATIONS), "shift_start": ("<", finished[0].start)})
	frappe.db.commit()
	log(summary())


def delete_demo():
	frappe.only_for("System Manager")
	work_orders = frappe.get_all("Work Order", filters={"production_item": FG_ITEM}, pluck="name")

	frappe.db.delete("Downtime Entry", {"workstation": ("in", WORKSTATIONS)})
	frappe.db.delete("OEE Log", {"workstation": ("in", WORKSTATIONS)})

	job_cards = frappe.get_all(
		"Job Card",
		filters={"work_order": ("in", work_orders or [""])},
		fields=["name", "docstatus"],
		order_by="sequence_id desc, creation desc",
	)
	for jc in job_cards:
		if jc.docstatus == 1:
			frappe.get_doc("Job Card", jc.name).cancel()
	for jc in job_cards:
		frappe.delete_doc("Job Card", jc.name, force=True, ignore_permissions=True)

	for name in work_orders:
		doc = frappe.get_doc("Work Order", name)
		if doc.docstatus == 1:
			doc.cancel()
		frappe.delete_doc("Work Order", name, force=True, ignore_permissions=True)

	for name in frappe.get_all("BOM", filters={"item": FG_ITEM}, pluck="name"):
		doc = frappe.get_doc("BOM", name)
		if doc.docstatus == 1:
			doc.cancel()
		frappe.delete_doc("BOM", name, force=True, ignore_permissions=True)

	for doctype, names in (
		("Item", [FG_ITEM, RM_ITEM]),
		("Workstation", WORKSTATIONS),
		("Operation", ROUTING),
		("Plant Floor", [PLANT_FLOOR]),
	):
		for name in names:
			if frappe.db.exists(doctype, name):
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)

	frappe.db.commit()
	log("OEE demo data deleted")


def log(message):
	print(message, flush=True)


# ---------------------------------------------------------------------------------------------
# Masters
# ---------------------------------------------------------------------------------------------


def ensure_shifts():
	if frappe.db.exists("Shift Definition", {"disabled": 0}):
		return
	for name, start, end, brk in (
		("Day Shift", "08:00:00", "20:00:00", ("Lunch", "13:00:00", "14:00:00")),
		("Night Shift", "20:00:00", "08:00:00", ("Rest", "23:00:00", "00:00:00")),
	):
		if not frappe.db.exists("Shift Definition", name):
			frappe.get_doc(
				{
					"doctype": "Shift Definition",
					"shift_name": name,
					"start_time": start,
					"end_time": end,
					"breaks": [{"break_name": brk[0], "from_time": brk[1], "to_time": brk[2]}],
				}
			).insert()


def create_masters(ctx):
	if not frappe.db.exists("Plant Floor", PLANT_FLOOR):
		frappe.get_doc({"doctype": "Plant Floor", "floor_name": PLANT_FLOOR, "company": ctx.company}).insert()

	for operation in ROUTING:
		if not frappe.db.exists("Operation", operation):
			frappe.get_doc({"doctype": "Operation", "name": operation}).insert(set_name=operation)

	for name, ideal_sec in [*LINE.values(), (SPARE, 0)]:
		frappe.get_doc(
			{
				"doctype": "Workstation",
				"workstation_name": name,
				"plant_floor": PLANT_FLOOR,
				# Several live Job Cards share a machine in the current shift
				"production_capacity": 5,
				"hour_rate": 200,
				"ideal_cycle_time_sec": ideal_sec,
			}
		).insert()

	make_item(RM_ITEM, "OEE Demo Cotton Fabric", "Raw Material", "Nos", 120, "52081110")
	make_item(FG_ITEM, "OEE Demo T-Shirt", "Products", "Nos", 0, "61091000")

	bom = frappe.get_doc(
		{
			"doctype": "BOM",
			"item": FG_ITEM,
			"company": ctx.company,
			"quantity": 1,
			"is_default": 1,
			"with_operations": 1,
			"rm_cost_as_per": "Valuation Rate",
			"items": [{"item_code": RM_ITEM, "qty": 1, "rate": 120}],
			"operations": [
				{
					"operation": op,
					"workstation": ws(op),
					"time_in_mins": LINE[op][1] / 60,
					"sequence_id": idx,
				}
				for idx, op in enumerate(ROUTING, start=1)
			],
		}
	).insert()
	bom.submit()
	ctx.bom = bom.name


def make_item(item_code, item_name, item_group, uom, rate, hsn):
	if frappe.db.exists("Item", item_code):
		return
	frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": item_code,
			"item_name": item_name,
			"item_group": item_group if frappe.db.exists("Item Group", item_group) else "All Item Groups",
			"stock_uom": uom,
			"is_stock_item": 1,
			"include_item_in_manufacturing": 1,
			"valuation_rate": rate,
			"standard_rate": rate,
			"gst_hsn_code": hsn if frappe.db.exists("DocType", "GST HSN Code") else None,
		}
	).insert()


# ---------------------------------------------------------------------------------------------
# Shifts
# ---------------------------------------------------------------------------------------------


def previous_windows(current: ShiftWindow, count: int) -> list[ShiftWindow]:
	"""The `count` shift instances that ended before `current` started, oldest first."""
	from oee_tracker.shift import get_shift_windows_for_date

	windows, day = [], current.shift_date
	while len(windows) < count:
		for window in sorted(
			get_shift_windows_for_date(ws("OEE Demo Cutting"), day), key=lambda w: w.start, reverse=True
		):
			if window.end <= current.start and window not in windows:
				windows.append(window)
		day = getdate(add_days(day, -1))
	return sorted(windows[:count], key=lambda w: w.start)


def make_work_order(ctx, qty, start: datetime):
	def warehouse(like):
		return frappe.db.get_value(
			"Warehouse", {"company": ctx.company, "is_group": 0, "name": ("like", like)}
		) or frappe.db.get_value("Warehouse", {"company": ctx.company, "is_group": 0})

	wo = frappe.get_doc(
		{
			"doctype": "Work Order",
			"production_item": FG_ITEM,
			"bom_no": ctx.bom,
			"qty": qty,
			"company": ctx.company,
			"planned_start_date": start,
			"skip_transfer": 1,
			"source_warehouse": warehouse("Stores%"),
			"fg_warehouse": warehouse("Finished Goods%"),
		}
	)
	wo.insert()
	wo.submit()
	return {
		jc.operation: jc.name
		for jc in frappe.get_all("Job Card", filters={"work_order": wo.name}, fields=["name", "operation"])
	}


# ---------------------------------------------------------------------------------------------
# Finished shifts
# ---------------------------------------------------------------------------------------------


def stop_times(window: ShiftWindow, offset, duration):
	start = (window.end if offset < 0 else window.start) + timedelta(minutes=offset)
	return start, start + timedelta(minutes=duration)


def run_finished_shift(ctx, window: ShiftWindow, plan):
	job_cards = make_work_order(ctx, plan["qty"], window.start)
	work_start = window.start + timedelta(minutes=5)
	work_end = window.end - timedelta(minutes=5)

	passed_on = plan["qty"]
	for op in ROUTING:
		stops = [stop_times(window, s[2], s[3]) for s in plan["stops"] if s[0] == op]
		good = passed_on - plan["loss"][op]
		complete_job_card(job_cards[op], work_start, work_end, stops, good, plan["qty"] - good)
		passed_on = good

	for op, reason, offset, duration, remarks in plan["stops"]:
		start, end = stop_times(window, offset, duration)
		add_downtime(ws(op), reason, start, end, remarks, job_cards[op])


def work_segments(start, end, stops):
	"""[start, end] minus the stops, as (from, to) pairs."""
	segments, cursor = [], start
	for s_start, s_end in sorted(stops):
		if s_start > cursor:
			segments.append((cursor, min(s_start, end)))
		cursor = max(cursor, s_end)
	if cursor < end:
		segments.append((cursor, end))
	return [(a, b) for a, b in segments if b > a]


def complete_job_card(name, start, end, stops, good_qty, loss_qty):
	"""Time logs around the stops, good qty spread over them, process loss, then submit."""
	jc = frappe.get_doc("Job Card", name)
	segments = work_segments(start, end, stops)
	total_minutes = sum((b - a).total_seconds() for a, b in segments)
	given = 0
	for idx, (a, b) in enumerate(segments):
		qty = (
			good_qty - given
			if idx == len(segments) - 1
			else int(good_qty * (b - a).total_seconds() / total_minutes)
		)
		given += qty
		jc.append("time_logs", {"from_time": a, "to_time": b, "completed_qty": qty})
	jc.process_loss_qty = loss_qty
	jc.save()
	jc.submit()


def add_downtime(workstation, reason, start, end, remarks=None, job_card=None):
	doc = frappe.get_doc(
		{
			"doctype": "Downtime Entry",
			"workstation": workstation,
			"downtime_reason": reason,
			"from_time": start,
			"to_time": end,
			"remarks": remarks,
			"job_card": job_card,
		}
	)
	doc.insert()
	return doc


# ---------------------------------------------------------------------------------------------
# Current shift
# ---------------------------------------------------------------------------------------------


# Live activity spans the last few hours; a shift that started more recently gets it squeezed in
LIVE_SPAN_MINUTES = 250


def run_current_shift(ctx, current: ShiftWindow):
	now = ctx.now
	elapsed = (now - current.start).total_seconds() / 60
	scale = min(1.0, max(elapsed - 1, 0.5) / LIVE_SPAN_MINUTES)
	if scale < 1:
		log(f"   the shift started {int(elapsed)} min ago: live activity is squeezed into that time")

	def ago(minutes):
		return now - timedelta(seconds=int(minutes * 60 * scale))

	# A: Cutting done and submitted; Stitching was running and is now STOPPED (breakdown); Packing NOT STARTED
	a = make_work_order(ctx, 300, ago(180))
	complete_job_card(a["OEE Demo Cutting"], ago(170), ago(60), [], 300, 0)
	start_job_card(a["OEE Demo Stitching"], ago(55))
	add_downtime(ws("OEE Demo Stitching"), "Machine Breakdown", ago(45), None, "Feed dog broken", a["OEE Demo Stitching"])

	# B: Cutting RUNNING
	b = make_work_order(ctx, 200, ago(30))
	start_job_card(b["OEE Demo Cutting"], ago(20))

	# C: Cutting finished the full quantity but nobody submitted it: TO SUBMIT
	c = make_work_order(ctx, 80, ago(240))
	jc = frappe.get_doc("Job Card", c["OEE Demo Cutting"])
	jc.append("time_logs", {"from_time": ago(230), "to_time": ago(175), "completed_qty": 80})
	jc.save()

	# D: Cutting started, then PAUSED by hand (not by a stop, so resuming a stop won't touch it)
	d = make_work_order(ctx, 150, ago(120))
	jc = frappe.get_doc("Job Card", d["OEE Demo Cutting"])
	jc.append("time_logs", {"from_time": ago(110), "to_time": ago(80), "completed_qty": 40})
	# Still to make, not lost: without it ERPNext books the rest as process loss on save
	jc.pending_qty = 110
	jc.is_paused = 1
	jc.save()

	# A short stop earlier in this shift that is already over (shows in live OEE and the register)
	add_downtime(ws("OEE Demo Cutting"), "Setup / Changeover", ago(40), ago(28), "Blade change")


def start_job_card(name, at):
	jc = frappe.get_doc("Job Card", name)
	jc.append("time_logs", {"from_time": at, "completed_qty": 0})
	jc.save()


# ---------------------------------------------------------------------------------------------


def summary():
	logs = frappe.get_all(
		"OEE Log",
		filters={"workstation": ("in", WORKSTATIONS)},
		fields=["workstation", "posting_date", "shift", "availability", "performance", "quality", "oee", "is_flagged"],
		order_by="shift_start asc, workstation asc",
	)
	lines = ["", "OEE Logs (A / P / Q = OEE):"]
	for r in logs:
		flag = "  [flagged]" if r.is_flagged else ""
		lines.append(
			f"  {r.posting_date} {r.shift:<12} {r.workstation:<24} "
			f"{r.availability:5.1f} / {r.performance:5.1f} / {r.quality:5.1f} = {r.oee:5.1f}{flag}"
		)
	entries = frappe.db.count("Downtime Entry", {"workstation": ("in", WORKSTATIONS)})
	lines += [
		"",
		f"Downtime Entries: {entries}",
		"Open /app/shopfloor and the OEE Tracker workspace to look around.",
	]
	return "\n".join(lines)
