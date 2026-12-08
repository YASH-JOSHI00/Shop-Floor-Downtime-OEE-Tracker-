from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from oee_tracker import api
from oee_tracker.tests.utils import (
	make_entry,
	make_reason,
	make_running_job_card,
	make_shift,
	make_workstation,
)

DAY = "2026-01-05"


class TestDowntimeEntry(IntegrationTestCase):
	def setUp(self):
		make_shift("_Test OEE Day", "08:00:00", "16:00:00")
		make_workstation("_Test OEE WS", shift="_Test OEE Day", ideal_cycle_time_sec=30)
		make_reason("_Test OEE Breakdown")

	def ws_status(self):
		return frappe.db.get_value("Workstation", "_Test OEE WS", "current_status")

	def test_reason_details_and_legacy_stop_reason(self):
		entry = make_entry("_Test OEE WS", f"{DAY} 09:00:00", f"{DAY} 09:30:00")
		self.assertEqual(entry.status, "Closed")
		self.assertEqual(entry.category, "Breakdown")
		self.assertEqual(entry.stop_reason, "Machine malfunction")
		self.assertEqual(entry.shift, "_Test OEE Day")
		self.assertEqual(entry.downtime, 30)

	def test_open_and_close(self):
		entry = make_entry("_Test OEE WS", f"{DAY} 09:00:00")
		self.assertEqual(entry.status, "Open")
		self.assertEqual(self.ws_status(), "Stopped")

		entry.to_time = f"{DAY} 09:20:00"
		entry.save()
		self.assertEqual(entry.status, "Closed")
		self.assertEqual(self.ws_status(), "Running")

	def test_only_one_open_entry_per_workstation(self):
		make_entry("_Test OEE WS", f"{DAY} 09:00:00")
		with self.assertRaises(frappe.ValidationError):
			make_entry("_Test OEE WS", f"{DAY} 09:10:00")

	def test_split_at_shift_end(self):
		entry = make_entry("_Test OEE WS", f"{DAY} 15:00:00", f"{DAY} 17:00:00")
		self.assertEqual(str(entry.to_time), f"{DAY} 16:00:00")
		self.assertEqual(entry.downtime, 60)
		remainder = frappe.get_all(
			"Downtime Entry",
			filters={"workstation": "_Test OEE WS", "from_time": f"{DAY} 16:00:00"},
			fields=["to_time", "downtime", "shift"],
		)
		self.assertEqual(len(remainder), 1)
		self.assertEqual(remainder[0].downtime, 60)
		self.assertFalse(remainder[0].shift)

	def test_operator_screen_api(self):
		started = api.start_downtime("_Test OEE WS", "_Test OEE Breakdown")
		self.assertEqual(started["status"], "Open")
		self.assertEqual(self.ws_status(), "Stopped")

		tiles = {t.name: t for t in api.get_workstation_status()}
		self.assertEqual(tiles["_Test OEE WS"].status, "Stopped")

		stopped = api.stop_downtime("_Test OEE WS")
		self.assertEqual(stopped["name"], started["name"])
		self.assertEqual(self.ws_status(), "Running")

		with self.assertRaises(frappe.ValidationError):
			api.stop_downtime("_Test OEE WS")


class TestJobCardHold(IntegrationTestCase):
	"""A stop puts the running Job Card On Hold; resuming the machine resumes it."""

	def setUp(self):
		make_shift("_Test OEE Day", "00:00:00", "23:59:00")
		make_workstation("_Test OEE WS", shift="_Test OEE Day", ideal_cycle_time_sec=30)
		make_reason("_Test OEE Breakdown")
		self.start = add_to_date(now_datetime(), hours=-2).replace(microsecond=0)
		self.jc = make_running_job_card("_Test OEE WS", self.start)

	def tearDown(self):
		# A running Job Card left behind would overlap the next test's one on the same machine
		frappe.db.rollback()

	def job_card(self):
		return frappe.get_doc("Job Card", self.jc.name)

	def open_logs(self, jc):
		return [row for row in jc.time_logs if not row.to_time]

	def test_operator_screen_stop_and_resume(self):
		stop_at = add_to_date(self.start, minutes=60)
		with patch("oee_tracker.api.now_datetime", return_value=stop_at):
			entry = api.start_downtime("_Test OEE WS", "_Test OEE Breakdown", job_card=self.jc.name)

		jc = self.job_card()
		self.assertEqual(jc.status, "On Hold")
		self.assertTrue(jc.is_paused)
		self.assertFalse(self.open_logs(jc))
		self.assertEqual(str(jc.time_logs[0].to_time), str(stop_at))
		self.assertTrue(frappe.db.get_value("Downtime Entry", entry["name"], "holds_job_card"))
		self.assertEqual(api.get_job_card_status(workstation="_Test OEE WS")[0].state, "Stopped")

		resume_at = add_to_date(stop_at, minutes=20)
		with patch("oee_tracker.api.now_datetime", return_value=resume_at):
			api.stop_downtime("_Test OEE WS")

		jc = self.job_card()
		self.assertEqual(jc.status, "Work In Progress")
		self.assertFalse(jc.is_paused)
		self.assertEqual(len(jc.time_logs), 2)
		self.assertEqual(str(self.open_logs(jc)[0].from_time), str(resume_at))
		self.assertFalse(frappe.db.get_value("Downtime Entry", entry["name"], "holds_job_card"))
		self.assertEqual(api.get_job_card_status(workstation="_Test OEE WS")[0].state, "Running")

	def test_form_entry_links_running_job_card_and_holds_it(self):
		entry = make_entry("_Test OEE WS", add_to_date(self.start, minutes=30))
		self.assertEqual(entry.job_card, self.jc.name)
		self.assertEqual(entry.work_order, self.jc.work_order)
		self.assertEqual(self.job_card().status, "On Hold")

		entry.reload()
		entry.to_time = add_to_date(self.start, minutes=45)
		entry.save()
		self.assertEqual(self.job_card().status, "Work In Progress")

	def test_job_card_paused_by_hand_stays_paused(self):
		jc = self.job_card()
		jc.pause_job(end_time=add_to_date(self.start, minutes=10))

		entry = make_entry("_Test OEE WS", add_to_date(self.start, minutes=20), job_card=self.jc.name)
		self.assertFalse(entry.holds_job_card)
		entry.to_time = add_to_date(self.start, minutes=40)
		entry.save()
		self.assertEqual(self.job_card().status, "On Hold")

	def test_deleting_open_stop_resumes_job_card(self):
		entry = make_entry("_Test OEE WS", add_to_date(self.start, minutes=30), job_card=self.jc.name)
		self.assertEqual(self.job_card().status, "On Hold")
		entry.reload()
		entry.delete()
		self.assertEqual(self.job_card().status, "Work In Progress")

	def test_closed_entry_logged_afterwards_does_not_touch_job_card(self):
		make_entry(
			"_Test OEE WS",
			add_to_date(self.start, minutes=10),
			add_to_date(self.start, minutes=20),
			job_card=self.jc.name,
		)
		jc = self.job_card()
		self.assertEqual(jc.status, "Work In Progress")
		self.assertEqual(len(self.open_logs(jc)), 1)
