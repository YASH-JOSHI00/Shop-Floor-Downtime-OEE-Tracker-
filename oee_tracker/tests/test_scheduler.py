from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime

from oee_tracker.oee import build_finished_shifts
from oee_tracker.tests.utils import make_shift, make_workstation

WS = "_Test OEE Night WS"
DAY = "2026-01-05"
NEXT_DAY = "2026-01-06"


@contextmanager
def freeze_time(moment):
	"""Clock of the OEE builder only (freezegun is not a dependency)."""
	moment = get_datetime(moment)
	with (
		patch("oee_tracker.oee.now_datetime", return_value=moment),
		patch("oee_tracker.oee.today", return_value=str(moment.date())),
	):
		yield


class TestHourlyBuild(IntegrationTestCase):
	def setUp(self):
		make_shift("_Test OEE Overnight", "20:00:00", "08:00:00")
		make_workstation(WS, shift="_Test OEE Overnight", ideal_cycle_time_sec=30)
		frappe.db.set_single_value("OEE Settings", "last_summary_date", None)
		patcher = patch("oee_tracker.oee.get_workstations", return_value=[WS])
		patcher.start()
		self.addCleanup(patcher.stop)

	def log_name(self):
		return frappe.db.get_value("OEE Log", {"workstation": WS, "posting_date": DAY})

	@patch("oee_tracker.alerts.send_daily_summary")
	def test_overnight_shift_waits_for_its_end(self, send):
		with freeze_time(f"{NEXT_DAY} 07:00:00"):
			build_finished_shifts()
		self.assertIsNone(self.log_name())
		send.assert_not_called()

		with freeze_time(f"{NEXT_DAY} 08:30:00"):
			build_finished_shifts()
		self.assertTrue(self.log_name())
		send.assert_called_once()
		self.assertEqual(str(send.call_args.args[0]), DAY)

	@patch("oee_tracker.alerts.send_daily_summary")
	def test_summary_is_sent_once(self, send):
		for hour in ("08:30:00", "09:30:00", "15:30:00"):
			with freeze_time(f"{NEXT_DAY} {hour}"):
				build_finished_shifts()
		send.assert_called_once()

	@patch("oee_tracker.alerts.send_daily_summary")
	def test_unchanged_log_is_not_saved_again(self, send):
		with freeze_time(f"{NEXT_DAY} 08:30:00"):
			build_finished_shifts()
		modified = frappe.db.get_value("OEE Log", self.log_name(), "modified")

		with freeze_time(f"{NEXT_DAY} 09:30:00"):
			build_finished_shifts()
		self.assertEqual(frappe.db.get_value("OEE Log", self.log_name(), "modified"), modified)
