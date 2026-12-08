### OEE Tracker

Shop floor downtime capture and OEE (Availability × Performance × Quality) for ERPNext.
It extends the standard **Downtime Entry** through custom fields, property setters and
`doc_events`. No ERPNext core files are edited.

### What it adds

| Area | Details |
| --- | --- |
| DocTypes | Downtime Reason, Shift Definition (+ Shift Break), OEE Log, OEE Settings (+ OEE Alert Role) |
| Custom fields | Downtime Entry: `downtime_reason`, `category`, `is_planned`, `status` (Open/Closed), `shift`, `job_card`, `work_order`. Workstation: `ideal_cycle_time_sec`, `current_status`. Job Card: `downtime_minutes` |
| Operator screen | `/app/shopfloor`: a tile per machine. Tap green to log a stop, tap red to resume. A stop puts the running Job Card On Hold and resuming resumes it (a Job Card paused by hand stays paused). Updates live and also polls every 30 s |
| Reports | Downtime Pareto, Downtime Register, OEE Summary, MTTR and MTBF, Shift Comparison |
| Workspace | **OEE Tracker**: number cards, OEE trend, top reasons, OEE by workstation |
| Scheduler | Hourly: long-stop alerts, and an OEE Log for every shift that has ended (within an hour of its end, overnight shifts included). Once all of yesterday's shifts are over, it emails yesterday's summary, once per day |
| Roles | Shopfloor Operator, Shopfloor Supervisor (reuses ERPNext's Maintenance User) |

### How OEE is computed

Per workstation, per shift, per day (stored in **OEE Log**):

- Planned production time = shift minutes − breaks − planned downtime
- Run time = planned production time − unplanned downtime
- Availability = run time ÷ planned production time
- Performance = ideal cycle time × total qty ÷ run time (capped at 100 % and flagged)
- Quality = good qty ÷ total qty

Quantities come from Job Card time logs, with process loss counted as rejected. If a site
doesn't use Job Cards, set **OEE Settings → Take Quantities From = Work Order** to use
Manufacture Stock Entries instead.

A workstation runs its **Default Shift** if one is set. Otherwise it runs every enabled
Shift Definition. Stops that cross a shift change are split at the boundary. Editing an
entry after its OEE Log was built re-runs that day in the background. **OEE Settings** also
has a button to rebuild any date range.

### Installation

```bash
cd $PATH_TO_YOUR_BENCH
bench get-app $URL_OF_THIS_REPO --branch main
bench --site <site> install-app oee_tracker
```

Install creates the custom fields, permissions, a default reason list, a "General Shift"
and dashboard widgets. It also maps old `stop_reason` values to Downtime Reasons.

After installing:

1. Set **Ideal Cycle Time** (and optionally **Default Shift**) on each Workstation.
2. Adjust Shift Definitions and Downtime Reasons.
3. Give operators the *Shopfloor Operator* role. Use User Permissions on Workstation to limit which machines each one sees.

### Tests

```bash
bench --site <test-site> run-tests --app oee_tracker
```

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/oee_tracker
pre-commit install
```

### License

mit
