### OEE Tracker

Shop floor downtime capture and OEE (Availability × Performance × Quality) for ERPNext.

Operators tap a tile when a machine stops and tap again when it runs. The app records the
downtime, puts the running Job Card On Hold, works out OEE per machine and shift, sends alerts
and a daily summary, and fills a set of reports and a dashboard.

It extends the standard ERPNext **Downtime Entry**, **Workstation** and **Job Card** through custom
fields, property setters and `doc_events`. No ERPNext core files are edited.

---

### Compatibility

| | |
| --- | --- |
| Frappe / ERPNext | **v16 only** (developed on Frappe 16.66, ERPNext 16.63) |
| Python | 3.14 or newer (`requires-python = ">=3.14"`) |
| Required apps | `erpnext` |
| Other apps | No HRMS dependency: shifts come from the app's own **Shift Definition** |

It does **not** run on v15: it uses the v16 **Sidebar** DocType and `/desk/...` routes, needs
Python 3.14, and its Job Card hold/resume logic is built against the v16 Job Card.

---

### Features at a glance

| Area | What it does |
| --- | --- |
| Operator screen | `/desk/shopfloor`: one tile per draft Job Card, coloured by state. Tap Running to log a stop, tap Stopped to resume |
| Downtime capture | Reason-based stops (category + planned/unplanned), one open stop per machine, auto-filled shift, Job Card, Work Order and operator |
| Job Card hold | A stop puts the running Job Card On Hold; resuming the machine resumes it |
| Shift split | A stop that crosses a shift change is split into one entry per shift |
| OEE | Availability, Performance and Quality per workstation, per shift, per day, stored in **OEE Log** |
| Live OEE | Today's figures so far, on the workspace number card |
| Alerts | Long-stop alert (email + system notification) once a stop stays open past a threshold |
| Daily summary | Email with plant OEE, per-machine figures, machines below target and machines with no stops logged |
| Reports | Downtime Pareto, Downtime Register, OEE Summary, MTTR and MTBF, Shift Comparison |
| Workspace | **OEE Tracker**: number cards, OEE trend, top downtime reasons, OEE by workstation |
| Roles | Shopfloor Operator, Shopfloor Supervisor (and ERPNext's Maintenance User) |
| Translations | Hindi (`translations/hi.csv`) |

---

### How it works

#### 1. Operator screen (Shop Floor page)

Route: `/desk/shopfloor` (also the home page of the Shopfloor Operator role).

One tile per **draft** Job Card on the workstations the user can see. Each tile shows the
operation, workstation, plant floor, Job Card, Work Order, item and `completed / planned` qty.

| State | Colour | Meaning | Tap does |
| --- | --- | --- | --- |
| Stopped | red | An open Downtime Entry on its machine (linked to it, or while it was running) | Resume dialog (optional remarks) |
| Running | green | A time log is open and the card is not paused | Reason picker, logs a stop |
| Paused | | Work started, no time log open | Hint to start it on the Job Card |
| Not Started | | No time logs yet | Hint |
| To Submit | | Full quantity done, all logs closed, not submitted | Hint |

- Filters: Status, Workstation (remembered in the browser) and Job Card.
- Live updates through the realtime event `oee_workstation_status` (sent on every Downtime
  Entry and Job Card change) plus a 30-second refresh.
- Submitted and cancelled Job Cards drop off the screen.
- Operators only see machines allowed by their **User Permissions** on Workstation.
- Any operator of a machine may resume it, even if a colleague on the previous shift logged the stop.

#### 2. Downtime Entry (standard ERPNext DocType, extended)

On every save (`overrides/downtime_entry.py`):

1. **Status** is set: `Open` while To Time is empty, `Closed` once it is set.
2. **One open stop per workstation**: a second one is refused.
3. **Reason details**: Category and Is Planned are copied from the **Downtime Reason**. The
   standard `stop_reason` Select is hidden and filled from the reason's *Legacy Stop Reason*, so
   ERPNext's own Downtime Analysis report keeps working. Old entries that only have `stop_reason`
   are mapped to a Downtime Reason.
4. **Job Card**: a stop logged from the form without a Job Card is linked to the Job Card running
   on that machine, if exactly one is running. The Work Order is fetched from it.
5. **Operator**: the employee assigned to the Job Card (the one on the open time log if several),
   else the employee linked to the current user.
6. **Shift**: the Shift Definition instance that contains From Time (overnight shifts included).
7. **Shift split**: a closed stop that crosses a shift boundary is cut at the boundary and the
   rest is saved as a new entry ("Continued from …").
8. **Maintenance Users** (without a supervisor role) may only change Remarks on Breakdown entries.

After saving:

- **Workstation → Current Status** is set to Stopped / Running and a realtime event is sent.
- **Job Card hold/resume**: an open stop pauses its draft Job Card like the Job Card's own
  Pause button (the open time log is closed at the stop's From Time). Closing the stop resumes
  it (a new time log starts at To Time). Only a Job Card that the stop put On Hold is resumed, so
  one paused by hand stays paused. If ERPNext refuses the change, the stop is still saved and the
  user is told.
- **Job Card → Downtime (Minutes)** is updated with the total of its closed stops.
- **OEE rebuild**: if the entry's days already have OEE Logs, they are rebuilt in the background.

The form also gets a red "Machine stopped since …" banner and a **Resume Machine** button while
Open. The list view shows Open (red), Planned (blue) and Closed (green).

#### 3. Shifts

**Shift Definition**: name, start time, end time and a table of breaks. A shift whose end time is
earlier than its start time ends the next day (night shifts). Total, break and planned minutes are
calculated on save.

Every **enabled** Shift Definition applies to every workstation. If none is enabled,
**OEE Settings → Default Shift** is used. Install creates a "General Shift" (09:00–18:00) when the
site has no shift.

#### 4. OEE calculation

Per workstation, per shift instance (`oee.py → compute_oee`):

```
planned production time = shift minutes − breaks − planned downtime
run time                = planned production time − unplanned downtime
Availability            = run time ÷ planned production time
Performance             = ideal cycle time × total qty ÷ run time   (capped at 100 %)
Quality                 = good qty ÷ total qty
OEE                     = Availability × Performance × Quality
```

- Downtime is counted only inside the shift and outside its breaks. An open stop counts up to now.
- **Ideal cycle time** is *Workstation → Ideal Cycle Time (Seconds per Unit)*.
- **Quantities** (OEE Settings → Take Quantities From):
  - **Job Card** (default): completed qty of Job Card time logs that ended in the shift. Process
    loss of submitted Job Cards counts as rejected, spread over their time logs.
  - **Work Order**: Manufacture Stock Entries of Work Orders that have an operation on the
    workstation, for sites that don't use Job Cards.
- When several shifts or days are combined (reports), OEE is weighted by time and quantity, not an
  average of percentages.

**OEE Log** stores every input and result: shift times, shift/break minutes, planned and
unplanned downtime, planned time, run time, number of stops, ideal cycle time, total/good/rejected
qty, A/P/Q/OEE, a **Flagged** check and Remarks.

##### Flagged OEE Logs

A log is flagged when part of the calculation could not be done or looks wrong. The reason is in
**Remarks**:

| Remark | Cause | What to do |
| --- | --- | --- |
| No production recorded in this shift; Performance and Quality skipped | No Job Card qty (or stock entries) in the shift | Check that operators record Job Cards. If the machine was not meant to run, log a *No Production Planned* stop or disable the Workstation |
| Ideal Cycle Time is not set on the Workstation; Performance skipped | Workstation has no ideal cycle time | Set it on the Workstation |
| Performance was N% (above 100%) | More was made than the ideal speed allows in the run time | Check the Ideal Cycle Time, or stops logged too long |

The log is still created so that Availability and downtime are kept and the problem is visible.
No log is created only when the **whole shift is a planned stop** (planned time = 0).

#### 5. Scheduled jobs (hourly)

| Job | What it does |
| --- | --- |
| `alerts.check_long_stops` | For every open stop longer than *Alert Threshold* (default 30 min): email + system notification to the reason's *Notify Role* and the *Alert Roles* in settings. Sent once per stop |
| `oee.build_finished_shifts` | Builds or refreshes the OEE Logs of every shift of yesterday and today that has ended, so each log appears within an hour of its shift ending (overnight shifts included). Unchanged logs are not re-saved. Once all of yesterday's shifts are over, sends yesterday's **daily summary** (once per day, tracked in *Last Summary Date*) |

The **daily summary** email lists plant OEE, every machine and shift with A/P/Q/OEE and downtime,
machines below the OEE target for *N* days in a row, and machines with no stops logged in the
last 7 days (a sign operators are not using the screen).

#### 6. Reports

All have From Date / To Date and Workstation / Plant Floor filters.

| Report | Shows | Extra filters |
| --- | --- | --- |
| **Downtime Pareto** | Stops and minutes per reason or category, % of total, cumulative %, with a Pareto chart and summary (total hours, stops, top cause) | Shift, Group By (Reason/Category), Include Planned |
| **Downtime Register** | Every stop: status, times, minutes, reason, category, planned, shift, operator, Job Card, Work Order, remarks. Open stops count to now | Reason, Category, Shift, Status |
| **OEE Summary** | A/P/Q/OEE against the target, with flagged shift count and a chart | Shift, Group By (Workstation and Date / Workstation / Date / Shift Log) |
| **MTTR and MTBF** | Per machine: failures, repair time, longest stop, operating time (from OEE Logs), MTTR, MTBF | Category (default Breakdown) |
| **Shift Comparison** | OEE per shift, or stops and downtime per operator | Group By (Shift/Operator) |

The **Workstation** form has an **OEE** button group that opens OEE Summary, Downtime Pareto and
Downtime Entries for that machine, and shows a red banner while it is stopped.

#### 7. Workspace

**OEE Tracker** (`/desk/oee-tracker`, also on the desk Apps screen):

- Number cards: **Today's OEE** (live, cached 5 min), **Downtime Minutes Today**,
  **Machines Stopped Now**, **Open Breakdowns**
- Charts: **OEE Trend** (daily, last month), **Top 5 Downtime Reasons** (unplanned, last 30 days),
  **OEE by Workstation** (last 30 days)

---

### DocTypes

| DocType | Type | Purpose |
| --- | --- | --- |
| Downtime Reason | Master | Reason name, Category, Is Planned, Notify Role, Legacy Stop Reason, Disabled, Description |
| Shift Definition | Master | Start/end time, breaks (child: **Shift Break**), calculated minutes |
| OEE Log | Transaction | One row per workstation, shift and day (`OEE-.YYYY.-.#####`) |
| OEE Settings | Single | See below |
| OEE Alert Role | Child | Role rows for alert and summary recipients |

**Default Downtime Reasons** (created on install):

| Reason | Category | Planned | Notify Role |
| --- | --- | --- | --- |
| Machine Breakdown | Breakdown | | Maintenance User |
| Unplanned Maintenance | Breakdown | | Maintenance User |
| Setup / Changeover | Setup | | |
| Waiting for Material | Material | | |
| Power Cut | Power | | Maintenance User |
| Operator Not Available | Manpower | | |
| Operator Error | Manpower | | |
| On-machine Quality Check | Quality | | |
| Quality Issue | Quality | | |
| Planned Maintenance | Other | ✔ | |
| No Production Planned | Other | ✔ | |
| Other | Other | | |

Categories: Breakdown, Material, Setup, Power, Manpower, Quality, Other.

#### OEE Settings

| Field | Default | Use |
| --- | --- | --- |
| Default Shift | first enabled shift | Used only when no Shift Definition is enabled |
| OEE Target | 85 % | Target line in reports and the daily summary |
| Take Quantities From | Job Card | Job Card or Work Order |
| Alert Threshold (minutes) | 30 | Long-stop alert after this many minutes |
| Alert Roles | Maintenance User, Shopfloor Supervisor | Get every long-stop alert |
| Send Daily Summary | on | |
| Summary Roles | Manufacturing Manager | Get the daily summary |
| Below Target Days | 3 | "Below target N days in a row" in the summary |
| Last Summary Date | | Set by the scheduler so the summary goes once per day |
| Rebuild OEE Logs (From / To Date + button) | | Rebuilds a date range (max one year) in the background. System Manager / Manufacturing Manager |

---

### Changes to standard DocTypes

**Custom fields**

| DocType | Fields |
| --- | --- |
| Downtime Entry | `downtime_reason` (required), `category`, `is_planned`, `status` (Open/Closed), `shift`, `alert_sent` (hidden), `job_card`, `work_order`, `holds_job_card` (hidden) |
| Workstation | `ideal_cycle_time_sec`, `current_status` (Running/Stopped/Idle) |
| Job Card | `downtime_minutes` |

**Property setters** on Downtime Entry: `stop_reason` hidden and not required, `to_time` not
required (an open stop has no To Time), `operator` not required (operators may not be linked to
an Employee).

**doc_events**: Downtime Entry `validate`, `on_update`, `on_trash`. Job Card `on_update`,
`on_submit`, `on_cancel`, `on_trash` (refresh open Shop Floor screens).

---

### Roles and permissions

| Role | Access |
| --- | --- |
| **Shopfloor Operator** | Shop Floor page; create Downtime Entries and edit their own; read Workstation, Plant Floor, Downtime Reason, Shift Definition; select Job Card and Work Order |
| **Shopfloor Supervisor** | Full Downtime Entry access; read Workstation, Job Card, Work Order, OEE Log; reports |
| **Maintenance User** (ERPNext) | Read Downtime Entries; may only add remarks to Breakdown entries |
| Manufacturing User / Manager, System Manager | As in ERPNext, plus OEE Log, OEE Settings and masters |

Permissions on standard DocTypes are added as Custom DocPerm rows on install and on every
migrate. Access an admin granted on top is never taken away.

---

### Installation

#### Prerequisites

- A Frappe **v16** bench with **ERPNext v16** installed on the site
- Python 3.14+
- Redis and the **socketio** process running (the Shop Floor page updates live through it)
- The **scheduler** enabled (hourly OEE Logs, alerts and the daily summary)
- An outgoing **Email Account** if you want long-stop alerts and the daily summary by email

#### Steps

```bash
# 1. Go to your bench
cd $PATH_TO_YOUR_BENCH

# 2. Get the app
bench get-app https://github.com/YASH-JOSHI00/Shop-Floor-Downtime-OEE-Tracker-.git --branch main

# 3. Install it on your site
bench --site <site> install-app oee_tracker

# 4. Run migrations and build assets
bench --site <site> migrate
bench build --app oee_tracker

# 5. Make sure the scheduler is on
bench --site <site> enable-scheduler

# 6. Restart (production) or start (development)
bench restart        # production
bench start          # development
```

Install (and every `bench migrate`) creates the roles, custom fields, property setters,
permissions and workspace widgets. A fresh install also creates the default reasons, a
"General Shift" if the site has none, default settings, and maps old `stop_reason` values to
Downtime Reasons.

Open **OEE Tracker** from the desk Apps screen (`/desk/oee-tracker`). Operators use
`/desk/shopfloor`.

#### After installing

1. Set **Ideal Cycle Time (Seconds per Unit)** on each Workstation.
2. Review **Shift Definitions** (times and breaks). Disable shifts you don't run.
3. Review **Downtime Reasons** and their Notify Roles.
4. Review **OEE Settings** (target, alert threshold, recipients, quantity source).
5. Give operators the **Shopfloor Operator** role and use **User Permissions** on Workstation to
   limit which machines each one sees.
6. Disable Workstations that are not in use, otherwise they get "no production" OEE Logs every shift.

#### Updating

```bash
cd $PATH_TO_YOUR_BENCH
bench update --apps oee_tracker     # or: cd apps/oee_tracker && git pull
bench --site <site> migrate
bench build --app oee_tracker
bench restart
```

#### Uninstall

```bash
bench --site <site> uninstall-app oee_tracker
```

`before_uninstall` removes the custom fields, property setters, the app's Custom DocPerm rows,
number cards and dashboard charts.

---

### Project layout

```
oee_tracker/
├── hooks.py                    app config, doc_events, scheduler
├── install.py                  install / migrate / uninstall: fields, permissions, widgets, defaults
├── setup/custom_fields.py      custom fields and property setters
├── overrides/
│   ├── downtime_entry.py       Downtime Entry logic (status, split, Job Card hold, rebuild)
│   └── job_card.py             realtime refresh of the Shop Floor page
├── shift.py                    shift windows, overlaps, boundaries
├── oee.py                      OEE calculation and OEE Log building
├── alerts.py                   long-stop alerts and daily summary
├── api.py                      Shop Floor page API and number cards
├── report_utils.py             shared report queries and weighted OEE
├── oee_tracker/
│   ├── doctype/                Downtime Reason, Shift Definition, Shift Break, OEE Log,
│   │                           OEE Settings, OEE Alert Role
│   ├── page/shopfloor/         operator screen
│   ├── report/                 the five reports
│   ├── workspace/, sidebar/    OEE Tracker workspace and sidebar
├── public/js/                  Downtime Entry form/list and Workstation form scripts
├── templates/emails/           daily summary email
├── patches/                    data migrations
├── translations/hi.csv         Hindi
└── tests/                      unit tests
```

---

### Tests

```bash
bench --site <test-site> run-tests --app oee_tracker
```

Covers Downtime Entry logic, OEE calculation, shifts, reports and the scheduler.

### Contributing

This app uses `pre-commit` for code formatting and linting. Please [install pre-commit](https://pre-commit.com/#installation) and enable it for this repository:

```bash
cd apps/oee_tracker
pre-commit install
```

### License

mit
