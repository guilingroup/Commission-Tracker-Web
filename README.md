# Commission Tracker (offline)

Reads the raw Excel exports (Jobsites, ChangeOrders and an optional job-filter file) and works out salesperson bonuses.
Everything runs on this computer: Python + SQLite + Streamlit.

    pip install -r requirements.txt
    streamlit run app.py
    python -m pytest -q          # synthetic Excel files built inside the tests

## Workflow
1. **Upload**: choose Jobsites.xlsx, ChangeOrders.xlsx and (optionally) a job-filter file (only the `Job` column is read) by file path (Browse or type). No cycle needed.
   The app re-reads each file from its path every time it opens (and when the file changes); it keeps no copy, only the payment history. Choosing files never records any payment.
2. **Overview**: three tables for the jobs in the filter file: under 50% (progress), 50% or more (waiting to pay), Final (waiting to pay).
   Tick *Add to pay*, optionally edit the amount, press the button. Tick *Detail* to see everything about a job, change orders and invoices included (the invoices are for viewing only, never exported).
   **Add from Search**: pick a found job and press *Add to 50% list* or *Add to Final list*. It appears, ticked, in that table even when the pay-cycle or salesperson filter hides it; then press *Add ticked jobs to pay*. Any job above 40% paid can be added to either table (an early payment is noted in History); a payment already made is never repeated. The added list lasts for the current session.
3. **Review**: check the list, tick "I have checked", pick the pay cycle (and optional paid date) and press *Move to history (paid)*. Only now is the history written.
4. **CO adjustments**: jobs already paid Final whose change orders changed later (only the difference is paid / taken back).
5. **History**: Prepaid and Final tables, revert a wrong transaction, and **Export / import** the whole history to move it to another computer.

## Rules (commission/core.py)
- % complete = Payments Received / Contract Price; ~50% when |% − 50| ≤ tolerance (default ±2%).
- 50% payment = Contract Price × rate (10%) × 50%.
- Final (job already paid 50% and at ≥ 99.5%): Final Payment = Payments Received; Tax = 4%;
  Net = Final Payment − Tax − change orders; Total = Net × rate; **Balance = Total − Paid Portion**.
- Only *Approved* change orders created by someone else than the salesperson are deducted;
  a job × salesperson can be set to "remove change orders" permanently.
- A job can have one PREPAID_50 and one FINAL payment only; the history is append-only (revert keeps a trace).

## Files in the data folder
- `settings.json`: selected salespersons, excluded jobs, tolerance.
- `payout_history.db` / `payout_history.csv` / `payout_reverted.csv`: the payment history (separate file, long term).
- `commission.db`: jobs, latest numbers, change orders, job filters.
- To move to another computer: History → Export, then History → Import on the other computer.

## Invoice pay-date cycles and the sales report
- In ⚙ Settings choose the **full Invoice Payments export** (columns Job, Date paid, Payment amount; Status optional - void/cancelled/refunded rows are ignored; Title, Total Price, Amount Paid, Invoice Balance, CreatedBy and CreatedDate are shown in the job *Detail*), the full Jobsites and the full ChangeOrders.
- Overview has an **Invoice pay cycle** box (cycle A = 1-15, cycle B = 16-end of month, newest cycle selected by default, or "All pay dates"). Only jobs with an invoice payment dated inside that cycle are listed; the 50% and Final tables also show the Jobsites Status and the invoice amount paid in the cycle. The "Invoice filter" switch turns this off.
- History → Actions → **Sales report**: choose a year (or all), press "Prepare sales report", then download. Sheets: Summary, Guilin Sales (jobs not closed), Finished Job, and one sheet per closing quarter ("Q4 2026 Sales Filing"). Closing quarter / month = date of the LAST invoice payment of a closed job. A job is closed when Jobsites Status is CLOSED, a Final is in the history, or it is paid in full. Every APPROVED change order has its own column (#1, #2, ...). Jobs without a Contract Price show 0.

## Box
- Install and sign in to **Box Drive**; the Box folders then appear on the PC. In ⚙ Settings → Box set the **Data folder** (Jobsites.xlsx, ChangeOrders.xlsx, Invoices.xlsx are picked by name and re-read when Box updates them) and the **History sync folder**.
- History sync is automatic: after every change the app writes `commission_history_latest.json` (plus a dated copy per day in `backup`, last 30 kept) to that folder; when the file was changed elsewhere the app takes it on start. If both sides changed, they are merged (reverts are kept). `payout_history.db` on the PC stays the master and its format is unchanged.
- Box permissions belong to the signed-in person, not to the app. If a folder cannot be reached, the app shows a warning with a button that opens Box in the browser to sign in.

## Manual edits and History tabs
- Overview: Contract Price, Received and Rate can be edited directly in the tables. The edit is kept (⚙ not needed), listed under "Manual edits" at the bottom of Overview (with Reset), and written as a Note on the payment in History ("Manual edit: Contract Price a -> b"). The Excel exports show the values used, without any marker.
- History has three tabs: **Overview** (filter by cycle / salesperson, move payments, totals), **Export** (History app JSON, History pay by cycle, Sales report by quarter) and **Import** (history file - Replace mode by default, which also overwrites the shared Box history file - and the Excel import of earlier payments).

## Settings in Box
- ⚙ Settings → Box → "Settings: keep them in a Box folder": choose the Box Drive folder and any file name. All settings are kept in that one JSON file and read every time the app starts; this computer's own paths (folders, files, sync state) stay in a small local file.
- If Box cannot be reached (not signed in / Box Drive not running) the app shows only a "Sign in to Box" screen with a button that opens Box in the browser - no old data is displayed. After signing in press Try again.

## Job notes
- Every row in the Overview tables ends with an editable **Note** column. A note belongs to the job: it is saved in one JSON file (⚙ Settings → Box → Job notes: choose a Box Drive folder and any file name; without a folder it stays on this computer), read again every time the app starts, and every change is kept in the job's log inside that file.
- Notes are shown in History (column "Job note") and are never written to the Excel exports.

## Missing files / not signed in to Box
If any configured data file or Box folder cannot be found (file moved, Box Drive not running, not signed in), the app shows only a
"A data file cannot be reached" screen - never the numbers read earlier. Fix the path/folder (expander on that screen) or sign in to Box, then press "Try again".

## Box only
The program reads data only from the Box data folder (Settings -> Box). Single local file paths are no longer used. Until a Box data folder is chosen the app shows only the "Choose your Box folders" screen.

## Box over the internet (default) - no Box Drive needed
Sign in with Box once (Settings screen at first start): paste the Client Secret of the Box app, press "Sign in with Box", sign in in the browser and grant access.
The Client ID and the four Box folder links are pre-filled and can be changed. The program mirrors the four folders into `CommissionData\box_cache`
(data is read only; settings, history and notes are written back to Box within seconds by a background uploader). The Client Secret and the sign-in are stored only in
`~\.commission_tracker_box.json` on this computer. Box permissions are those of the signed-in person. Redirect URI registered in the Box app: `http://localhost:8501`.
If a file was changed on Box and on this computer at the same time, the Box version wins on this computer (the history is merged again automatically).
