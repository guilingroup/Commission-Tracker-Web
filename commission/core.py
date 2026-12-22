"""Core logic: storage (SQLite), ingestion of Excel exports, commission rules.

Design rules
- Uploading a file NEVER writes payouts. It only stores data (snapshots).
- Payouts are written only by record_payout() and are never updated/overwritten.
- (job_no, PREPAID_50) and (job_no, FINAL) are unique -> a job can't be paid twice.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import date, datetime
from pathlib import Path

import openpyxl

DEFAULT_RATE = 0.10      # commission rate (editable per job)
TAX_RATE = 0.04          # sales tax deducted from the final payment
PREPAID, FINAL, ADJUST = "PREPAID_50", "FINAL", "ADJUST"

# ---------------------------------------------------------------- helpers
def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def job_no(text) -> str | None:
    """'AGC123456 12 Main St' -> '123456'; 'GC654321 - Name - X' -> '654321'."""
    t = str(text or "")
    m = re.match(r"^\s*[A-Za-z]{0,4}(\d{6})", t) or re.search(r"(\d{6})", t)
    return m.group(1) if m else None


def to_num(v) -> float | None:
    if v is None or v == "" or str(v).strip() in {"--", "-"}:
        return None
    try:
        return float(str(v).replace("$", "").replace(",", "").replace("\xa0", "").replace(" ", ""))
    except ValueError:
        return None


def to_date(v) -> str | None:
    """datetime / 'm/d/YYYY h:mm AM' / 'YYYY-MM-DD' -> 'YYYY-MM-DD' (None if unreadable)."""
    if v is None or str(v).strip() == "":
        return None
    if isinstance(v, (datetime, date)):
        return v.strftime("%Y-%m-%d")
    t = str(v).strip()
    for fmt in ("%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M", "%m/%d/%Y", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return None


def cycle_of(d: date | datetime) -> str:
    return f"{d.year:04d}-{d.month:02d}-{'A' if d.day <= 15 else 'B'}"


def cycle_label(c: str) -> str:
    y, m, half = c.split("-")
    mon = date(int(y), int(m), 1).strftime("%b")
    last = (date(int(y) + (int(m) == 12), int(m) % 12 + 1, 1) - date(int(y), int(m), 1)).days
    return f"{mon} 1-15, {y}" if half == "A" else f"{mon} 16-{last}, {y}"


def read_table(path, required: list[str]) -> list[dict]:
    """Find the header row (skips blank/title rows) and return rows as dicts."""
    ws = openpyxl.load_workbook(path, data_only=True, read_only=True).worksheets[0]
    rows = ws.iter_rows(values_only=True)
    header = None
    out = []
    for i, r in enumerate(rows):
        if header is None:
            cells = [str(c).strip() if c is not None else "" for c in r]
            if all(q in cells for q in required):
                header = cells
            elif i > 15:
                raise ValueError(f"Could not find a header row with these columns: {required}")
            continue
        if any(v is not None for v in r):
            out.append(dict(zip(header, r)))
    if header is None:
        raise ValueError(f"Could not find a header row with these columns: {required}")
    return out

# ---------------------------------------------------------------- storage
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs(
  job_no TEXT PRIMARY KEY, job_name TEXT, salesperson TEXT,
  rate REAL NOT NULL DEFAULT 0.10);
CREATE TABLE IF NOT EXISTS snapshots(
  id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, filename TEXT, stored_path TEXT,
  uploaded_at TEXT, cycle TEXT, rows INTEGER);
CREATE TABLE IF NOT EXISTS job_snapshots(
  snapshot_id INTEGER, job_no TEXT, invoiced REAL, received REAL, status TEXT, contract REAL,
  PRIMARY KEY(snapshot_id, job_no));
CREATE TABLE IF NOT EXISTS job_filter(
  snapshot_id INTEGER, job_no TEXT, label TEXT, PRIMARY KEY(snapshot_id, job_no));
CREATE TABLE IF NOT EXISTS invoice_payments(
  snapshot_id INTEGER, job_no TEXT, label TEXT, client TEXT, invoice TEXT, date_paid TEXT, amount REAL, status TEXT);
CREATE INDEX IF NOT EXISTS ix_invpay_job ON invoice_payments(job_no);
CREATE TABLE IF NOT EXISTS job_invoices(
  snapshot_id INTEGER, job_no TEXT, title TEXT, status TEXT, total_price REAL, amount_paid REAL, balance REAL,
  date_paid TEXT, created_by TEXT, created_date TEXT);
CREATE INDEX IF NOT EXISTS ix_jobinv_job ON job_invoices(job_no);
CREATE TABLE IF NOT EXISTS change_orders(
  job_no TEXT, co_id TEXT, title TEXT, total_price REAL, status TEXT, created_by TEXT,
  snapshot_id INTEGER, PRIMARY KEY(job_no, co_id));
"""

HIST_SCHEMA = """
CREATE TABLE IF NOT EXISTS hist.payouts(
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_no TEXT NOT NULL, kind TEXT NOT NULL,
  amount REAL NOT NULL, cycle TEXT NOT NULL, salesperson TEXT, note TEXT,
  detail TEXT, created_at TEXT NOT NULL, paid_date TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS hist.ux_payout_once ON payouts(job_no, kind)
  WHERE kind IN ('PREPAID_50','FINAL');
CREATE TABLE IF NOT EXISTS hist.payouts_reverted(
  id INTEGER PRIMARY KEY AUTOINCREMENT, orig_id INTEGER, job_no TEXT NOT NULL, kind TEXT NOT NULL,
  amount REAL NOT NULL, cycle TEXT NOT NULL, salesperson TEXT, note TEXT, detail TEXT,
  created_at TEXT NOT NULL, paid_date TEXT, reverted_at TEXT NOT NULL, reason TEXT);
CREATE TABLE IF NOT EXISTS hist.payouts_moved(
  id INTEGER PRIMARY KEY AUTOINCREMENT, payout_id INTEGER NOT NULL, job_no TEXT, kind TEXT, old_cycle TEXT, new_cycle TEXT, moved_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS hist.co_skip(
  job_no TEXT NOT NULL, co_id TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(job_no, co_id));
CREATE TABLE IF NOT EXISTS hist.co_ignore(
  job_no TEXT NOT NULL, saler_key TEXT NOT NULL, salesperson TEXT, created_at TEXT NOT NULL, PRIMARY KEY(job_no, saler_key));
"""


class DB(sqlite3.Connection):
    data_dir: Path


def connect(data_dir) -> DB:
    d = Path(data_dir)
    for sub in ("uploads/jobsites", "uploads/change_orders", "uploads/job_filter"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(d / "commission.db", factory=DB, check_same_thread=False)   # Streamlit runs dialogs/fragments on other threads
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    for table, cols in (("job_snapshots", {"contract": "REAL"}),
                        ("jobs", {"project_manager": "TEXT", "job_type": "TEXT", "created_date": "TEXT"}),
                        ("change_orders", {"created_date": "TEXT", "status_date": "TEXT"})):
        have = [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]
        for col, typ in cols.items():                                          # DB tạo bởi bản cũ
            if col not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
    conn.execute("ATTACH DATABASE ? AS hist", (str(d / "payout_history.db"),))
    conn.executescript(HIST_SCHEMA)
    if "paid_date" not in [r["name"] for r in conn.execute("PRAGMA hist.table_info(payouts)")]:
        conn.execute("ALTER TABLE hist.payouts ADD COLUMN paid_date TEXT")      # file lịch sử tạo bởi bản cũ
    conn.data_dir = d
    return conn


def _store_copy(conn, kind: str, src) -> str:
    """Không còn lưu bản sao file đã upload: chỉ cần dữ liệu đã đọc vào DB + lịch sử trả tiền."""
    return ""


def tidy(conn) -> dict:
    """Dọn dữ liệu cũ, KHÔNG đụng lịch sử trả tiền: xóa file upload cũ, chỉ giữ bản mới nhất của mỗi job,
    bỏ các dòng 'lần upload' không còn dữ liệu nào trỏ tới (file lọc job giữ nguyên)."""
    files = size = 0
    up = conn.data_dir / "uploads"
    for kind in ("jobsites", "change_orders", "job_filter"):
        for f in (up / kind).glob("*"):
            if f.is_file():
                size += f.stat().st_size
                f.unlink()
                files += 1
    n = conn.execute("DELETE FROM job_snapshots WHERE snapshot_id NOT IN "
                     "(SELECT MAX(snapshot_id) FROM job_snapshots GROUP BY job_no)").rowcount
    conn.execute("""DELETE FROM snapshots WHERE kind='jobsites' AND id NOT IN (SELECT snapshot_id FROM job_snapshots)
                    AND id<>(SELECT MAX(id) FROM snapshots WHERE kind='jobsites')""")
    conn.execute("""DELETE FROM snapshots WHERE kind='change_orders' AND id NOT IN (SELECT snapshot_id FROM change_orders)
                    AND id<>(SELECT MAX(id) FROM snapshots WHERE kind='change_orders')""")
    conn.execute("UPDATE snapshots SET stored_path=''")
    conn.commit()
    conn.execute("VACUUM")
    return {"files": files, "bytes": size, "snapshot_rows": n}


def _new_snapshot(conn, kind, src, stored, cycle, rows) -> int:
    cur = conn.execute(
        "INSERT INTO snapshots(kind,filename,stored_path,uploaded_at,cycle,rows) VALUES(?,?,?,?,?,?)",
        (kind, Path(src).name, str(stored), datetime.now().isoformat(timespec="seconds"),
         cycle or cycle_of(datetime.now()), rows))
    return cur.lastrowid

# ---------------------------------------------------------------- ingest
def ingest_jobsites(conn, src, cycle: str | None = None) -> dict:
    rows = read_table(src, ["Job Name", "Contract Price", "Payments Received", "Salesperson*"])
    parsed, skipped = [], 0
    for r in rows:
        jn = job_no(r.get("Job Name"))
        if not jn:
            skipped += 1
            continue
        parsed.append((jn, str(r["Job Name"]).strip(), (str(r.get("Salesperson*") or "").strip() or None),
                       to_num(r.get("Amount Invoiced")), to_num(r.get("Payments Received")),
                       str(r.get("Status") or ""), to_num(r.get("Contract Price")),
                       {"project_manager": ", ".join(x.strip() for x in str(r.get("Project Manager") or "").splitlines() if x.strip()) or None,
                        "job_type": str(r.get("Job Type") or "").strip() or None,
                        "created_date": to_date(r.get("Created"))}))
    stored = _store_copy(conn, "jobsites", src)
    sid = _new_snapshot(conn, "jobsites", src, stored, cycle, len(parsed))
    new_jobs = 0
    for jn, name, sp, inv, rec, st, contract, extra in parsed:
        if not conn.execute("SELECT 1 FROM jobs WHERE job_no=?", (jn,)).fetchone():
            new_jobs += 1
        # upsert keeps rate + excluded untouched
        conn.execute("""INSERT INTO jobs(job_no,job_name,salesperson) VALUES(?,?,?)
                        ON CONFLICT(job_no) DO UPDATE SET job_name=excluded.job_name,
                        salesperson=COALESCE(excluded.salesperson, jobs.salesperson)""", (jn, name, sp))
        conn.execute("""UPDATE jobs SET project_manager=COALESCE(?,project_manager), job_type=COALESCE(?,job_type),
                        created_date=COALESCE(?,created_date) WHERE job_no=?""",
                     (extra["project_manager"], extra["job_type"], extra["created_date"], jn))
        conn.execute("INSERT OR REPLACE INTO job_snapshots(snapshot_id,job_no,invoiced,received,status,contract) VALUES(?,?,?,?,?,?)",
                     (sid, jn, inv, rec, st, contract))
    conn.commit()
    blank = sum(1 for x in parsed if not x[6])
    tidy_res = tidy(conn)
    return {"snapshot_id": sid, "rows": len(parsed), "new_jobs": new_jobs, "skipped": skipped,
            "with_contract_price": len(parsed) - blank, "blank_contract_price": blank}


def ingest_change_orders(conn, src, cycle: str | None = None) -> dict:
    rows = read_table(src, ["Job", "CO ID#", "Total price", "Status", "Created by"])
    stored = _store_copy(conn, "change_orders", src)
    sid = _new_snapshot(conn, "change_orders", src, stored, cycle, len(rows))
    n = 0
    for r in rows:
        jn = job_no(r.get("Job"))
        if not jn or r.get("CO ID#") is None:
            continue
        co_id = str(int(float(r["CO ID#"]))) if str(r["CO ID#"]).replace(".", "").isdigit() else str(r["CO ID#"])
        conn.execute("""INSERT OR REPLACE INTO change_orders(job_no,co_id,title,total_price,status,created_by,
                        snapshot_id,created_date,status_date) VALUES(?,?,?,?,?,?,?,?,?)""",
                     (jn, co_id, str(r.get("Title") or "").strip(), to_num(r.get("Total price")) or 0.0,
                      str(r.get("Status") or ""), str(r.get("Created by") or "").strip(), sid,
                      to_date(r.get("Created date")), to_date(r.get("Status change date"))))
        n += 1
    conn.commit()
    tidy(conn)
    return {"snapshot_id": sid, "rows": n}

JOB_FILTER_HEADERS = {"job", "job name", "job no", "job no.", "job number"}


def read_job_filter(path) -> list[dict]:
    """File lọc job: CHỈ dùng cột tên job ('Job'). Mọi cột khác bỏ qua. Trả về danh sách job duy nhất."""
    ws = openpyxl.load_workbook(path, data_only=True, read_only=True).worksheets[0]
    col, seen, out = None, set(), []
    for i, r in enumerate(ws.iter_rows(values_only=True)):
        if col is None:
            cells = [str(x).strip().lower() if x is not None else "" for x in r]
            hit = [k for k, v in enumerate(cells) if v in JOB_FILTER_HEADERS]
            if hit:
                col = hit[0]
            elif i > 15:
                break
            continue
        jn = job_no(r[col]) if col < len(r) else None
        if jn and jn not in seen:
            seen.add(jn)
            out.append({"job_no": jn, "label": str(r[col]).strip()})
    if col is None:
        raise ValueError("Could not find the job column (header 'Job') in the filter file.")
    return out


VOID_STATUS = ("void", "cancel", "declin", "fail", "refund", "reject")


def _head_key(h) -> str:
    """'Date Paid' / 'DATEPAID' / ' date  paid ' -> 'datepaid' (invoice file headers are matched ignoring case and spaces)."""
    return re.sub(r"\s+", "", str(h if h is not None else "")).lower()


def read_invoice_rows(path) -> list[dict]:
    """Every row of the invoice file as {normalized header: value}. The header row is the first one with a Job column; [] when there is none."""
    ws = openpyxl.load_workbook(path, data_only=True, read_only=True).worksheets[0]
    header, out = None, []
    for i, r in enumerate(ws.iter_rows(values_only=True)):
        if header is None:
            keys = [_head_key(x) for x in r]
            if "job" in keys:
                header = keys
            elif i > 15:
                break
            continue
        if any(v is not None for v in r):
            out.append(dict(zip(header, r)))
    return out


def read_invoice_payments(path, rows: list[dict] | None = None) -> list[dict]:
    """Payments of the invoice file (Job, Client, Invoice, Date paid, Payment amount / Amount Paid, Status). Column names are matched ignoring case/spaces.
    Payments that are void / cancelled / refunded are skipped. Returns [] when the file has no date column (an old job-only filter file)."""
    rows = read_invoice_rows(path) if rows is None else rows
    if not rows:
        return []
    pick = lambda *names: next((n for n in names if n in rows[0]), None)
    kd, ka = pick("datepaid", "paymentdate", "paiddate", "date"), pick("paymentamount", "amountpaid", "amount", "payment")
    kc, ki, ks = pick("client", "customer"), pick("invoice", "invoice#"), pick("status")
    if not kd or not ka:
        return []
    out = []
    for r in rows:
        jn, d, amt = job_no(r.get("job")), to_date(r.get(kd)), to_num(r.get(ka))
        stt = str(r.get(ks) or "").strip() if ks else ""
        if not jn or not d or amt is None or any(v in stt.lower() for v in VOID_STATUS):
            continue
        out.append({"job_no": jn, "label": str(r["job"]).strip(), "client": (str(r.get(kc) or "").strip() or None) if kc else None,
                    "invoice": (str(r.get(ki) or "").strip() or None) if ki else None, "date_paid": d, "amount": amt, "status": stt})
    return out


# job_invoices column -> (normalized header in the invoice file, converter)
_txt = lambda v: (str(v).strip() or None) if v is not None else None
INVOICE_COLS = {"title": ("title", _txt), "status": ("status", _txt), "total_price": ("totalprice", to_num), "amount_paid": ("amountpaid", to_num),
                "balance": ("invoicebalance", to_num), "date_paid": ("datepaid", to_date), "created_by": ("createdby", _txt),
                "created_date": ("createddate", to_date)}
INVOICE_SUMS = ("total_price", "amount_paid", "balance")


def read_job_invoices(path, rows: list[dict] | None = None) -> list[dict]:
    """Every invoice of the invoice file, paid or not, void ones included (shown in the job Detail only, never used in a calculation).
    A column the file does not have stays None."""
    out = []
    for r in read_invoice_rows(path) if rows is None else rows:
        jn = job_no(r.get("job"))
        x = {k: conv(r.get(h)) for k, (h, conv) in INVOICE_COLS.items()}
        if jn and any(v is not None for v in x.values()):
            out.append({"job_no": jn, **x})
    return out


def job_invoices(conn, jn: str) -> list[dict]:
    """Invoices of one job, oldest created first (no created date = last)."""
    return [dict(r) for r in conn.execute(f"""SELECT {",".join(INVOICE_COLS)} FROM job_invoices WHERE job_no=?
                                              ORDER BY created_date IS NULL, created_date, rowid""", (jn,))]


def invoice_totals(invoices: list[dict]) -> dict:
    """Totals of the money columns over all listed invoices; None when a column has no value at all."""
    out = {}
    for k in INVOICE_SUMS:
        vals = [x[k] for x in invoices if x[k] is not None]
        out[k] = round(sum(vals), 2) if vals else None
    return out


def ingest_job_filter(conn, src, cycle: str | None = None) -> dict:
    """The 'invoice' file: the jobs in it are the Overview filter; when it has Date paid + Payment amount the payments are stored too
    (this is what the pay-date cycle filter and the sales report use). Every invoice is also kept in job_invoices for the job Detail."""
    items = read_job_filter(src)
    rows = read_invoice_rows(src)
    pays, invoices = read_invoice_payments(src, rows), read_job_invoices(src, rows)
    stored = _store_copy(conn, "job_filter", src)
    sid = _new_snapshot(conn, "job_filter", src, stored, cycle, len(items))
    for it in items:
        conn.execute("INSERT OR REPLACE INTO job_filter VALUES(?,?,?)", (sid, it["job_no"], it["label"]))
    for x in pays:
        conn.execute("INSERT INTO invoice_payments VALUES(?,?,?,?,?,?,?,?)",
                     (sid, x["job_no"], x["label"], x["client"], x["invoice"], x["date_paid"], x["amount"], x["status"]))
    conn.executemany(f"INSERT INTO job_invoices(snapshot_id,job_no,{','.join(INVOICE_COLS)}) VALUES({','.join('?' * (len(INVOICE_COLS) + 2))})",
                     [(sid, x["job_no"], *(x[k] for k in INVOICE_COLS)) for x in invoices])
    conn.commit()
    known = {r["job_no"] for r in conn.execute("SELECT job_no FROM jobs")}
    return {"snapshot_id": sid, "jobs": len(items), "payments": len(pays),
            "not_in_jobsites": len([i for i in items if i["job_no"] not in known])}


def has_invoice_dates(conn) -> bool:
    return conn.execute("SELECT 1 FROM invoice_payments LIMIT 1").fetchone() is not None


def invoice_cycles(conn) -> list[str]:
    """Pay cycles (newest first) that contain at least one invoice payment."""
    ds = [r[0] for r in conn.execute("SELECT DISTINCT date_paid FROM invoice_payments")]
    return sorted({cycle_of(datetime.strptime(d, "%Y-%m-%d")) for d in ds}, reverse=True)


def _cycle_range(cycle: str) -> tuple[str, str]:
    y, m, half = cycle.split("-")
    y, m = int(y), int(m)
    last = (date(y + (m == 12), m % 12 + 1, 1) - date(y, m, 1)).days
    return (f"{y:04d}-{m:02d}-01", f"{y:04d}-{m:02d}-15") if half == "A" else (f"{y:04d}-{m:02d}-16", f"{y:04d}-{m:02d}-{last:02d}")


def invoice_paid_in_cycle(conn, cycle: str) -> dict[str, float]:
    """{job_no: total invoice payments dated inside the cycle}."""
    a, b = _cycle_range(cycle)
    return {r["job_no"]: r["t"] for r in conn.execute(
        "SELECT job_no, SUM(amount) t FROM invoice_payments WHERE date_paid BETWEEN ? AND ? GROUP BY job_no", (a, b))}


def invoice_jobs(conn, cycle: str | None) -> set[str] | None:
    """Jobs that have an invoice payment dated inside the pay cycle (cycle None = every job of the invoice file).
    None = no invoice file loaded (no filtering). An old job-only filter file (no dates) filters by its job list whatever the cycle."""
    if not has_invoice_dates(conn):
        return filter_jobs(conn)
    if cycle is None:
        return {r[0] for r in conn.execute("SELECT DISTINCT job_no FROM invoice_payments")}
    return set(invoice_paid_in_cycle(conn, cycle))


def job_filters_list(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("""SELECT s.id,s.filename,s.cycle,s.uploaded_at,
                (SELECT COUNT(*) FROM job_filter f WHERE f.snapshot_id=s.id) AS jobs
                FROM snapshots s WHERE s.kind='job_filter' ORDER BY s.id DESC""")]


def delete_job_filter(conn, snapshot_id: int) -> int:
    """Xóa một file lọc job đã upload (chỉ ảnh hưởng danh sách lọc, không đụng lịch sử đã trả). Trả về số job đã bỏ."""
    row = conn.execute("SELECT 1 FROM snapshots WHERE id=? AND kind='job_filter'", (snapshot_id,)).fetchone()
    if not row:
        raise ValueError("Filter file not found.")
    n = conn.execute("DELETE FROM job_filter WHERE snapshot_id=?", (snapshot_id,)).rowcount
    conn.execute("DELETE FROM invoice_payments WHERE snapshot_id=?", (snapshot_id,))
    conn.execute("DELETE FROM job_invoices WHERE snapshot_id=?", (snapshot_id,))
    conn.execute("DELETE FROM snapshots WHERE id=?", (snapshot_id,))
    conn.commit()
    return n


def filter_jobs(conn, cycle: str | None = None) -> set[str] | None:
    """Job set of the loaded filter file(s); None if there is no filter file (= no filtering). cycle=None -> all filter files."""
    if cycle is None:
        snaps = [r["id"] for r in conn.execute("SELECT id FROM snapshots WHERE kind='job_filter'")]
    else:
        snaps = [r["id"] for r in conn.execute("SELECT id FROM snapshots WHERE kind='job_filter' AND cycle=?", (cycle,))]
    if not snaps:
        return None
    q = ",".join("?" * len(snaps))
    return {r["job_no"] for r in conn.execute(f"SELECT job_no FROM job_filter WHERE snapshot_id IN ({q})", snaps)}


# ---------------------------------------------------------------- source files by PATH (nothing copied, nothing kept)
SOURCES = {"js": ("Jobsites", ingest_jobsites), "co": ("ChangeOrders", ingest_change_orders), "jf": ("Invoice payments", ingest_job_filter)}


def _sig(p: Path) -> str:
    st_ = p.stat()
    return f"{st_.st_mtime_ns}:{st_.st_size}"


def _wipe_source(conn, key: str):
    if key == "js":
        conn.execute("DELETE FROM job_snapshots"); conn.execute("DELETE FROM snapshots WHERE kind='jobsites'")
    elif key == "co":
        conn.execute("DELETE FROM change_orders"); conn.execute("DELETE FROM snapshots WHERE kind='change_orders'")
    else:
        conn.execute("DELETE FROM job_filter"); conn.execute("DELETE FROM invoice_payments"); conn.execute("DELETE FROM job_invoices")
        conn.execute("DELETE FROM snapshots WHERE kind='job_filter'")
    conn.commit()


def sync_sources(conn, settings: dict, force: bool = False) -> dict:
    """The data is read from the file paths saved in settings['paths'] ({'js','co','jf'}). On every call each file is checked (modified time + size);
    a new path or a changed file is re-read, replacing the previous numbers. A file that is not there is reported and the last numbers stay.
    Returns {'loaded': {key: info}, 'errors': {key: message}, 'sigs': {...}}; the caller saves 'sigs' in settings."""
    paths, sigs = dict(settings.get("paths") or {}), dict(settings.get("sigs") or {})
    out = {"loaded": {}, "errors": {}, "sigs": sigs}
    bdir = (settings.get("box_data_dir") or "").strip().strip('"')
    if bdir:                                              # a (Box Drive) data folder overrides the single file paths
        if Path(bdir).is_dir():
            paths.update(folder_sources(bdir))
        else:
            out["errors"]["box"] = f"Data folder not found: {bdir}"
    for key, (title, fn) in SOURCES.items():
        raw = (paths.get(key) or "").strip().strip('"')
        if not raw:
            if sigs.pop(key, None) is not None or force:
                _wipe_source(conn, key)
            continue
        p = Path(raw)
        if not p.is_file():
            out["errors"][key] = f"{title} file not found: {raw}"
            continue
        sg = f"{p}|{_sig(p)}|v3"                      # v3: the invoice file now also fills job_invoices (v2: Date paid) -> files read by an older build are read again once
        if sigs.get(key) == sg and not force:
            continue
        try:
            if key == "js": read_table(p, ["Job Name", "Contract Price", "Payments Received", "Salesperson*"])   # check the file is readable BEFORE replacing anything
            elif key == "co": read_table(p, ["Job", "CO ID#", "Total price", "Status", "Created by"])
            else: read_job_filter(p)
            _wipe_source(conn, key)
            out["loaded"][key] = fn(conn, p)
            sigs[key] = sg
        except Exception as e:                      # bad file: say so, keep going
            out["errors"][key] = f"{title}: {e}"
    return out


# ---------------------------------------------------------------- rules
def prepay_amount(contract: float, rate: float) -> float:
    return round(contract * rate * 0.5, 2)


def co_ignored(conn, jn: str, salesperson: str | None) -> bool:
    return conn.execute("SELECT 1 FROM hist.co_ignore WHERE job_no=? AND saler_key=?", (jn, norm(salesperson))).fetchone() is not None


def set_co_ignore(conn, jn: str, salesperson: str | None, on: bool = True):
    """Loại bỏ (hoặc khôi phục) toàn bộ change order của job này đối với saler này: không trừ vào Final nữa, kể cả các CO mới về sau."""
    if on:
        conn.execute("INSERT OR IGNORE INTO hist.co_ignore VALUES(?,?,?,?)",
                     (jn, norm(salesperson), salesperson, datetime.now().isoformat(timespec="seconds")))
    else:
        conn.execute("DELETE FROM hist.co_ignore WHERE job_no=? AND saler_key=?", (jn, norm(salesperson)))
    conn.commit()


def co_skipped(conn, jn: str) -> set[str]:
    """Change orders of this job the user UNTICKED (not deducted). Default = every eligible CO is ticked (deducted)."""
    return {r["co_id"] for r in conn.execute("SELECT co_id FROM hist.co_skip WHERE job_no=?", (jn,))}


def set_co_skip(conn, jn: str, co_id: str, skip: bool):
    if skip:
        conn.execute("INSERT OR IGNORE INTO hist.co_skip VALUES(?,?,?)", (jn, str(co_id), datetime.now().isoformat(timespec="seconds")))
    else:
        conn.execute("DELETE FROM hist.co_skip WHERE job_no=? AND co_id=?", (jn, str(co_id)))
    conn.commit()


def co_ignore_list(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT job_no,salesperson,created_at FROM hist.co_ignore ORDER BY created_at DESC")]


def deducted_change_orders(conn, jn: str, salesperson: str | None) -> float:
    """Approved COs NOT created by the salesperson are deducted from the commission base
    (trừ khi job × saler này đã được 'loại bỏ change order')."""
    if co_ignored(conn, jn, salesperson):
        return 0.0
    tot, skip = 0.0, co_skipped(conn, jn)
    for r in conn.execute("SELECT co_id,total_price,status,created_by FROM change_orders WHERE job_no=?", (jn,)):
        if r["co_id"] in skip:
            continue
        if r["status"].lower().startswith("approved") and norm(r["created_by"]) != norm(salesperson):
            tot += r["total_price"]
    return round(tot, 2)


FINAL_KEYS = ["final_payment", "tax", "change_orders", "net", "rate", "total_commission", "already_paid", "fee", "balance"]


def cascade_final(v: dict, changed: str | None = None) -> dict:
    """Excel formulas of the Closing Jobs table, re-applied after the user edits ONE column:
    tax = 4% x final_payment | net = final - tax - change_orders | total = net x rate |
    balance = total - already_paid (như Excel: phí thẻ/vay chỉ để tham khảo, KHÔNG trừ vào Balance).  Editing a derived column (net/total/balance) overrides it
    and only the columns to its right are recalculated; editing balance changes nothing else."""
    v = {k: float(v.get(k) or 0.0) for k in FINAL_KEYS}
    if changed == "final_payment":
        v["tax"] = v["final_payment"] * TAX_RATE
    if changed in (None, "final_payment", "tax", "change_orders"):
        v["net"] = v["final_payment"] - v["tax"] - v["change_orders"]
    if changed in (None, "final_payment", "tax", "change_orders", "net", "rate"):
        v["total_commission"] = v["net"] * v["rate"]
    if changed != "balance":
        v["balance"] = v["total_commission"] - v["already_paid"]
    return v


def change_order_detail(conn, jn: str, salesperson: str | None) -> list[dict]:
    """Every change order of a job and how it is treated (same rule as deducted_change_orders)."""
    out, ign, skip = [], co_ignored(conn, jn, salesperson), co_skipped(conn, jn)
    for r in conn.execute("SELECT co_id,title,total_price,status,created_by,created_date,status_date FROM change_orders WHERE job_no=?", (jn,)):
        if ign:
            treat = "Ignored (change orders removed for this salesperson)"
        elif not r["status"].lower().startswith("approved"):
            treat = "Ignored (not approved)"
        elif norm(r["created_by"]) == norm(salesperson):
            treat = "Kept in base (created by the salesperson)"
        else:
            treat = "Deducted (created by someone else)"
        eligible = (not ign) and r["status"].lower().startswith("approved") and norm(r["created_by"]) != norm(salesperson)
        if eligible and r["co_id"] in skip:
            treat = "Not deducted (you unticked it)"
        out.append({"job_no": jn, "eligible": eligible, "deduct": eligible and r["co_id"] not in skip, "co_id": r["co_id"], "title": r["title"], "total_price": r["total_price"],
                    "status": r["status"], "created_by": r["created_by"], "treatment": treat,
                    "created_date": r["created_date"], "status_date": r["status_date"]})
    out.sort(key=lambda x: int(x["co_id"]) if str(x["co_id"]).isdigit() else 0)
    return out


def job_info(conn, jn: str) -> dict | None:
    """Everything known about one job: master data, latest numbers and payout history."""
    j = conn.execute("""SELECT j.*, js.contract, js.invoiced, js.received, js.status FROM jobs j
                        LEFT JOIN job_snapshots js ON js.job_no=j.job_no AND js.snapshot_id=
                          (SELECT MAX(snapshot_id) FROM job_snapshots WHERE job_no=j.job_no)
                        WHERE j.job_no=?""", (jn,)).fetchone()
    if not j:
        return None
    d = dict(j)
    d["payouts"] = [dict(p) for p in conn.execute(
        "SELECT kind,amount,cycle,paid_date,note,created_at FROM hist.payouts WHERE job_no=? ORDER BY id", (jn,))]
    d["change_orders"] = change_order_detail(conn, jn, d["salesperson"])
    return d


def final_calc(received: float, rate: float, deducted_co: float, already_paid: float, fee: float = 0.0) -> dict:
    """Full precision (like Excel); amounts are rounded to cents only when written to history."""
    return cascade_final({"final_payment": received, "tax": received * TAX_RATE, "change_orders": deducted_co,
                          "rate": rate, "already_paid": already_paid, "fee": fee})


def paid_total(conn, jn: str) -> float:
    return conn.execute("SELECT COALESCE(SUM(amount),0) FROM hist.payouts WHERE job_no=?", (jn,)).fetchone()[0]


def classify(pct, has_prepaid: bool, has_final: bool, tol=0.02, final_min=0.995) -> str:
    """Pure rule: which state is a job in?"""
    if has_final:
        return "FINAL_PAID"
    if has_prepaid:
        return "READY_FINAL" if pct is not None and pct >= final_min else "PREPAID"
    if pct is None:
        return "NO_INVOICE"
    if pct >= final_min:                  # 50% never paid but the job is already at 100%: goes straight to Final (Paid Portion = 0)
        return "READY_FINAL"
    eps = 1e-9   # float safety: |0.48-0.5| is 0.02000000000000002
    if abs(pct - 0.5) <= tol + eps:
        return "READY_50"
    return "MISSED_50" if pct > 0.5 else "WAITING"   # MISSED = passed the window unpaid


def _names(salespersons) -> set[str] | None:
    return {norm(x) for x in salespersons} if salespersons else None


MANUAL_FIELDS = {"contract": "Contract Price", "received": "Received", "rate": "Rate"}


def manual_note(entry: dict) -> str:
    """Text for the history Note of a payment whose inputs were edited by hand in Overview ('' if none)."""
    parts = []
    for k, title in MANUAL_FIELDS.items():
        e = (entry or {}).get(k)
        if e is None:
            continue
        f = (lambda v: f"{v:.0%}" if k == "rate" and v is not None else f"{(v or 0.0):,.2f}")
        parts.append(f"{title} {f(e.get('orig'))} -> {f(e['v'])}")
    return ("Manual edit: " + "; ".join(parts)) if parts else ""


def job_overview(conn, tol=0.02, final_min=0.995, salespersons=None, excluded=(), include_excluded=False,
                 only_jobs=None, overrides=None) -> list[dict]:
    """One row per job (latest snapshot) with payout state and suggested next amount.
    salespersons: list of names (None/empty = all). excluded: job_nos hidden from every view."""
    q = """SELECT j.job_no,j.job_name,j.salesperson,j.rate,js.contract,js.invoiced,js.received,js.status
           FROM jobs j JOIN job_snapshots js ON js.job_no=j.job_no
           WHERE js.snapshot_id=(SELECT MAX(snapshot_id) FROM job_snapshots WHERE job_no=j.job_no)
           ORDER BY j.job_no"""
    want, excluded, out = _names(salespersons), set(excluded), []
    for r in conn.execute(q):
        is_ex = r["job_no"] in excluded
        if only_jobs is not None and r["job_no"] not in only_jobs:
            continue
        if (is_ex and not include_excluded) or (want and norm(r["salesperson"]) not in want):
            continue
        pays = {p["kind"]: p for p in conn.execute(
            "SELECT * FROM hist.payouts WHERE job_no=? ORDER BY id", (r["job_no"],))}
        man = (overrides or {}).get(r["job_no"]) or {}
        inv = man["contract"]["v"] if "contract" in man else r["contract"]
        rec = man["received"]["v"] if "received" in man else (r["received"] or 0.0)
        pct = rec / inv if inv and inv > 0 else None
        state = classify(pct, PREPAID in pays, FINAL in pays, tol, final_min)
        row = dict(r) | {"contract": inv, "received": rec, "contract_file": r["contract"], "received_file": r["received"] or 0.0, "manual": man,
                         "pct": pct, "state": state, "excluded": is_ex, "suggested": None, "calc": None,
                         "prepaid_amount": pays[PREPAID]["amount"] if PREPAID in pays else None,
                         "prepaid_cycle": pays[PREPAID]["cycle"] if PREPAID in pays else None,
                         "final_amount": pays[FINAL]["amount"] if FINAL in pays else None,
                         "final_cycle": pays[FINAL]["cycle"] if FINAL in pays else None}
        if state in ("READY_50", "MISSED_50"):
            row["suggested"] = prepay_amount(inv, r["rate"])
        elif state == "READY_FINAL":
            row["calc"] = final_calc(rec, r["rate"], deducted_change_orders(conn, r["job_no"], r["salesperson"]),
                                     paid_total(conn, r["job_no"]))
            row["suggested"] = row["calc"]["balance"]
            if PREPAID not in pays:                    # at 100% but 50% never paid: also offered in the 50% table (user picks one)
                row["prepay_suggested"] = prepay_amount(inv, r["rate"])
        out.append(row)
    return out


def jobs_without_contract(conn) -> list[dict]:
    """Jobs whose latest data has no Contract Price, with the reason."""
    last = conn.execute("SELECT MAX(id) FROM snapshots WHERE kind='jobsites'").fetchone()[0]
    out = []
    for r in conn.execute("""SELECT j.job_no,j.job_name,j.salesperson,js.snapshot_id,js.received
                             FROM jobs j JOIN job_snapshots js ON js.job_no=j.job_no
                             WHERE js.snapshot_id=(SELECT MAX(snapshot_id) FROM job_snapshots WHERE job_no=j.job_no)
                               AND (js.contract IS NULL OR js.contract<=0) ORDER BY j.job_no"""):
        out.append({"job_no": r["job_no"], "job_name": r["job_name"], "salesperson": r["salesperson"],
                    "received": r["received"],
                    "reason": "Contract Price cell is blank/0 in the latest file" if r["snapshot_id"] == last
                    else "Not in the latest Jobsites file"})
    return out


WHERE_TEXT = {"READY_50": "~50% reached, waiting to be paid",
              "MISSED_50": "Past 50% but 50% not paid yet",
              "WAITING": "Under 50%",
              "PREPAID": "50% paid · waiting for 100%",
              "READY_FINAL": "100% reached, Final waiting to be paid",
              "FINAL_PAID": "Fully paid (50% + Final)",
              "NO_INVOICE": "No Contract Price"}


def search_jobs(conn, query: str, tol=0.02, final_min=0.995, excluded=(), match_all=False) -> list[dict]:
    """Tìm theo số job, tên job/khách, salesperson, PM (không phân biệt hoa thường), bỏ qua bộ lọc sidebar.
    Mỗi kết quả cho biết đang ở phần nào + khoản 50% / Final đã trả (số tiền, kỳ, ngày trả)."""
    q = norm(query)
    if not q and not match_all:        # blank query = nothing, unless the caller filters by status and wants every job
        return []
    excluded = set(excluded)
    rows = job_overview(conn, tol, final_min, None, (), include_excluded=True)
    extra = {r["job_no"]: r for r in conn.execute("SELECT job_no,project_manager FROM jobs")}
    co_hay: dict[str, str] = {}                      # tìm theo mã / tiêu đề change order cũng ra job chứa nó
    for r in conn.execute("SELECT job_no,co_id,title FROM change_orders"):
        co_hay[r["job_no"]] = co_hay.get(r["job_no"], "") + " " + str(r["co_id"] or "") + " " + str(r["title"] or "")
    out, seen = [], set()
    for r in rows:
        hay = norm(" ".join(str(x or "") for x in (r["job_no"], r["job_name"], r["salesperson"],
                                                    (extra.get(r["job_no"]) or {"project_manager": ""})["project_manager"]))) + " " + norm(co_hay.get(r["job_no"], ""))
        if q in hay:
            seen.add(r["job_no"])
            pays = {p["kind"]: p for p in conn.execute("SELECT * FROM hist.payouts WHERE job_no=? ORDER BY id", (r["job_no"],))}
            out.append({**r, "where": WHERE_TEXT[r["state"]] + (" · EXCLUDED" if r["job_no"] in excluded else ""),
                        "in_jobsites": True, "prepaid": dict(pays[PREPAID]) if PREPAID in pays else None,
                        "final": dict(pays[FINAL]) if FINAL in pays else None})
    # job chỉ có trong lịch sử đã trả (chưa có trong Jobsites)
    for jn in sorted({p["job_no"] for p in conn.execute("SELECT job_no FROM hist.payouts")} - seen):
        if q in norm(jn):
            pays = {p["kind"]: p for p in conn.execute("SELECT * FROM hist.payouts WHERE job_no=? ORDER BY id", (jn,))}
            out.append({"job_no": jn, "job_name": None, "salesperson": (next(iter(pays.values()))["salesperson"]),
                        "contract": None, "received": None, "pct": None, "state": "FINAL_PAID" if FINAL in pays else "PREPAID",
                        "where": ("Fully paid (50% + Final)" if FINAL in pays else "50% paid") + " · not in Jobsites",
                        "in_jobsites": False, "prepaid": dict(pays[PREPAID]) if PREPAID in pays else None,
                        "final": dict(pays[FINAL]) if FINAL in pays else None})
    return out


def adjustments(conn, salespersons=None, excluded=(), only_jobs=None) -> list[dict]:
    """Jobs already FINAL-paid whose commission changed (new/changed change orders). + = pay more, - = claw back."""
    want, excluded, out = _names(salespersons), set(excluded), []
    for p in conn.execute("SELECT * FROM hist.payouts WHERE kind=?", (FINAL,)):
        jn = p["job_no"]
        if jn in excluded or (want and norm(p["salesperson"]) not in want) or (only_jobs is not None and jn not in only_jobs):
            continue
        det = json.loads(p["detail"] or "{}")
        if det.get("imported"):
            continue
        rate = det.get("rate", DEFAULT_RATE)
        snap = conn.execute("SELECT received FROM job_snapshots WHERE job_no=? ORDER BY snapshot_id DESC LIMIT 1",
                            (jn,)).fetchone()
        if not snap or snap["received"] is None:      # no Jobsites numbers for this job: unknown is not zero, nothing to compare
            continue
        rec = snap["received"]
        calc = final_calc(rec, rate, deducted_change_orders(conn, jn, p["salesperson"]), paid_total(conn, jn))
        if abs(calc["balance"]) >= 0.01:
            out.append({"job_no": jn, "salesperson": p["salesperson"], "calc": calc, "delta": calc["balance"],
                        "prev_change_orders": det.get("change_orders", 0.0)})
    return out

# ---------------------------------------------------------------- history (write-once, separate file)
HIST_COLS = ["id", "job_no", "kind", "amount", "cycle", "paid_date", "salesperson", "note", "created_at"]
DETAIL_COLS = ["contract", "final_payment", "tax", "change_orders", "net", "rate", "total_commission",
               "already_paid", "fee", "suggested"]


def flatten_detail(p: dict) -> dict:
    """Breakdown stored with a payout. Prepaid rows saved without 'contract' fall back to amount*2/rate."""
    d = json.loads(p.get("detail") or "{}") if isinstance(p, dict) else {}
    out = {k: d.get(k) for k in DETAIL_COLS}
    if out["contract"] is None and p["kind"] == PREPAID and d.get("rate"):
        out["contract"] = round(p["amount"] * 2 / d["rate"], 2)
    return out


def record_payout(conn, jn: str, kind: str, amount: float, cycle: str, note: str = "", detail: dict | None = None,
                  paid_date=None):
    """Append a payout. PREPAID_50 / FINAL can only exist once per job (raises ValueError).
    The amount is whatever the user confirmed (may differ from the suggestion)."""
    job = conn.execute("SELECT salesperson FROM jobs WHERE job_no=?", (jn,)).fetchone()
    detail = {k: round(v, 4) if isinstance(v, float) else v for k, v in (detail or {}).items()}
    try:
        conn.execute("""INSERT INTO hist.payouts(job_no,kind,amount,cycle,salesperson,note,detail,created_at,paid_date)
                        VALUES(?,?,?,?,?,?,?,?,?)""",
                     (jn, kind, round(amount, 2), cycle, job["salesperson"] if job else None, note,
                      json.dumps(detail), datetime.now().isoformat(timespec="seconds"), to_date(paid_date)))
    except sqlite3.IntegrityError:
        raise ValueError(f"Job {jn}: a {kind} payment already exists in the history; it will not be overwritten.") from None
    conn.commit()
    export_history_csv(conn)


def export_history_csv(conn):
    """Human-readable copy of the history, rewritten after every payout: <data_dir>/payout_history.csv"""
    import csv
    with open(conn.data_dir / "payout_history.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(HIST_COLS + DETAIL_COLS + ["job_name"])
        for r in conn.execute("""SELECT p.*, j.job_name FROM hist.payouts p
                                 LEFT JOIN jobs j ON j.job_no=p.job_no ORDER BY p.id"""):
            fl = flatten_detail(dict(r))
            w.writerow([r[k] for k in HIST_COLS] + [fl[k] for k in DETAIL_COLS] + [r["job_name"]])
    with open(conn.data_dir / "payout_reverted.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["orig_id", "job_no", "kind", "amount", "cycle", "paid_date", "created_at", "reverted_at", "reason", "note"])
        for r in conn.execute("SELECT * FROM hist.payouts_reverted ORDER BY id"):
            w.writerow([r[k] for k in ("orig_id", "job_no", "kind", "amount", "cycle", "paid_date", "created_at",
                                       "reverted_at", "reason", "note")])


def revert_payout(conn, payout_id: int, reason: str = "") -> dict:
    """Hủy một giao dịch đã chốt: chuyển sang bảng payouts_reverted (giữ dấu vết), giải phóng chỗ để ghi nhận lại.
    Không revert Prepaid khi job còn khoản Final (phải revert Final trước)."""
    p = conn.execute("SELECT * FROM hist.payouts WHERE id=?", (payout_id,)).fetchone()
    if not p:
        raise ValueError("Transaction not found (it may already have been reverted).")
    if p["kind"] == PREPAID and conn.execute("SELECT 1 FROM hist.payouts WHERE job_no=? AND kind=?",
                                              (p["job_no"], FINAL)).fetchone():
        raise ValueError(f"Job {p['job_no']} still has a Final payment. Revert the Final first, then the Prepaid.")
    conn.execute("""INSERT INTO hist.payouts_reverted(orig_id,job_no,kind,amount,cycle,salesperson,note,detail,created_at,
                    paid_date,reverted_at,reason) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                 (p["id"], p["job_no"], p["kind"], p["amount"], p["cycle"], p["salesperson"], p["note"], p["detail"],
                  p["created_at"], p["paid_date"], datetime.now().isoformat(timespec="seconds"), reason.strip()))
    conn.execute("DELETE FROM hist.payouts WHERE id=?", (payout_id,))
    conn.commit()
    export_history_csv(conn)
    return {"job_no": p["job_no"], "kind": p["kind"], "amount": p["amount"]}


def move_payouts(conn, payout_ids: list[int], new_cycle: str) -> int:
    """Move payments to another pay cycle (e.g. recorded in the wrong cycle). Amounts never change; each move leaves a trace in payouts_moved."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])-[AB]", new_cycle or ""):
        raise ValueError("Pick a valid pay cycle.")
    n, now_ = 0, datetime.now().isoformat(timespec="seconds")
    for pid in payout_ids:
        p = conn.execute("SELECT id,job_no,kind,cycle FROM hist.payouts WHERE id=?", (pid,)).fetchone()
        if not p or p["cycle"] == new_cycle:
            continue
        conn.execute("INSERT INTO hist.payouts_moved(payout_id,job_no,kind,old_cycle,new_cycle,moved_at) VALUES(?,?,?,?,?,?)",
                     (p["id"], p["job_no"], p["kind"], p["cycle"], new_cycle, now_))
        conn.execute("UPDATE hist.payouts SET cycle=? WHERE id=?", (new_cycle, pid))
        n += 1
    conn.commit()
    export_history_csv(conn)
    return n


def reverted_list(conn) -> list[dict]:
    return [dict(r) for r in conn.execute("""SELECT r.*, j.job_name FROM hist.payouts_reverted r
                                              LEFT JOIN jobs j ON j.job_no=r.job_no ORDER BY r.id DESC""")]


def read_paid_history(path) -> list[dict]:
    """File 'đã trả từ trước': cột A = job, 'Paid 100%' = Paid Portion (số đã trả lúc 50%; sự có mặt của job
    nghĩa là Final cũng đã trả), 'Paid 50%' = cột tham khảo (gấp 2 lần Paid Portion ở rate 10%, gấp 4 ở rate 5%)."""
    ws = openpyxl.load_workbook(path, data_only=True, read_only=True).worksheets[0]
    items, hdr = [], None
    for r in ws.iter_rows(values_only=True):
        cells = [str(x).strip().lower() if x is not None else "" for x in r]
        if hdr is None:
            if "paid 50%" in cells and "paid 100%" in cells:
                hdr = (cells.index("paid 50%"), cells.index("paid 100%"))
            continue
        jn = job_no(r[0])
        if not jn:
            continue
        ref, paid = to_num(r[hdr[0]]), to_num(r[hdr[1]])
        rate = round(0.2 * paid / ref, 4) if ref and paid else None     # Paid Portion = hợp đồng x rate x 0.5, 'Paid 50%' = hợp đồng x 10%
        items.append({"job_no": jn, "label": str(r[0]).strip(), "paid_portion": paid, "ref_50": ref, "rate": rate})
    if hdr is None:
        raise ValueError("Could not find the two columns 'Paid 50%' and 'Paid 100%'.")
    return items


def _import_job(conn, jn: str):
    return conn.execute("""SELECT j.salesperson,j.rate,js.received FROM jobs j JOIN job_snapshots js
                           ON js.job_no=j.job_no AND js.snapshot_id=(SELECT MAX(snapshot_id) FROM job_snapshots WHERE job_no=j.job_no)
                           WHERE j.job_no=?""", (jn,)).fetchone()


def import_final_calc(conn, jn: str, paid: float, rate: float | None = None) -> dict | None:
    """Final tính như bình thường (Balance = Total - Paid Portion) từ dữ liệu Jobsites/ChangeOrders; None nếu thiếu Jobsites."""
    j = _import_job(conn, jn)
    if not j or j["received"] is None:
        return None
    return final_calc(j["received"], rate or j["rate"], deducted_change_orders(conn, jn, j["salesperson"]), paid)


def preview_import(conn, items: list[dict]) -> list[dict]:
    have = {(p["job_no"], p["kind"]): p for p in payouts_for(conn)}
    out = []
    for it in items:
        j = _import_job(conn, it["job_no"])
        paid = it["paid_portion"] or 0.0
        calc = import_final_calc(conn, it["job_no"], paid, it["rate"])
        out.append({**it, "in_jobsites": j is not None, "calc": calc, "final": calc["balance"] if calc else None,
                    "has_prepaid": (it["job_no"], PREPAID) in have, "has_final": (it["job_no"], FINAL) in have})
    return out


def import_paid_history(conn, items: list[dict], cycle: str, source: str = "", paid_date=None) -> dict:
    """Mỗi job: Prepaid = Paid Portion trong file; Final = tự tính (nếu đã có dữ liệu Jobsites, không thì để chờ, nhập lại sau).
    Không bao giờ ghi đè: khoản nào đã có thì bỏ qua."""
    done, skipped, pending, rate_set = [], [], [], []
    note = f"imported from paid file{(': ' + source) if source else ''}"
    for it in items:
        jn, paid = it["job_no"], it["paid_portion"] or 0.0
        if it["rate"] and _import_job(conn, jn) and abs(_import_job(conn, jn)["rate"] - it["rate"]) > 1e-9:
            set_rate(conn, jn, it["rate"])
            rate_set.append((jn, it["rate"]))
        try:
            record_payout(conn, jn, PREPAID, paid, cycle, note, {"from_import": True, "rate": it["rate"]}, paid_date)
            done.append((jn, PREPAID, paid))
        except ValueError as e:
            skipped.append((jn, PREPAID, str(e)))
        calc = import_final_calc(conn, jn, paid_total(conn, jn), it["rate"])
        if calc is None:
            pending.append(jn)
            continue
        try:
            record_payout(conn, jn, FINAL, calc["balance"], cycle, note + " (Final auto-calculated)",
                          {**calc, "from_import": True, "suggested": calc["balance"]}, paid_date)
            done.append((jn, FINAL, calc["balance"]))
        except ValueError as e:
            skipped.append((jn, FINAL, str(e)))
    return {"recorded": done, "skipped": skipped, "final_pending": pending, "rate_set": rate_set}


def imported_count(conn) -> int:
    return sum(1 for p in conn.execute("SELECT detail FROM hist.payouts")
               if (lambda d: d.get("imported") or d.get("from_import"))(json.loads(p["detail"] or "{}")))


def remove_imported(conn) -> dict:
    """Hoàn tác các lần nhập từ file: sao lưu payout_history.db rồi xóa các khoản có đánh dấu nhập."""
    backup = conn.data_dir / f"payout_history_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    conn.commit()
    src = sqlite3.connect(conn.data_dir / "payout_history.db")
    dst = sqlite3.connect(backup)
    src.backup(dst); dst.close(); src.close()
    ids = [p["id"] for p in conn.execute("SELECT id,detail FROM hist.payouts")
           if (lambda d: d.get("imported") or d.get("from_import"))(json.loads(p["detail"] or "{}"))]
    for i in ids:
        conn.execute("DELETE FROM hist.payouts WHERE id=?", (i,))
    conn.commit()
    export_history_csv(conn)
    return {"removed": len(ids), "backup": str(backup)}


def payouts_for(conn, cycle=None, salespersons=None) -> list[dict]:
    want = _names(salespersons)
    rows = [dict(r) for r in conn.execute("""SELECT p.*, j.job_name FROM hist.payouts p
                                             LEFT JOIN jobs j ON j.job_no=p.job_no ORDER BY p.id""")]
    return [r for r in rows if (not cycle or r["cycle"] == cycle) and (not want or norm(r["salesperson"]) in want)]


def set_rate(conn, jn: str, rate: float):
    conn.execute("UPDATE jobs SET rate=? WHERE job_no=?", (rate, jn))
    conn.commit()


def snapshots_list(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT id,kind,filename,cycle,rows,uploaded_at FROM snapshots ORDER BY id DESC")]


def latest_cycle(conn) -> str | None:
    r = conn.execute("SELECT cycle FROM snapshots WHERE kind IN ('jobsites','job_filter') ORDER BY id DESC LIMIT 1").fetchone()
    return r["cycle"] if r else None

# ---------------------------------------------------------------- settings (persist between runs)
SETTINGS_URL_DEFAULT = "https://guilingroup.app.box.com/folder/449721199175"
SETTINGS_DEFAULT = {"paths": {}, "sigs": {}, "salespersons": [], "excluded_jobs": [], "tol": 0.02, "final_min": 0.995, "use_job_filter": True, "invoice_cycle": "AUTO",
                    "box_data_dir": "", "box_hist_dir": "", "box_notes_dir": "", "notes_file": "job_notes.json",
                    "box_notes_url": "https://guilingroup.app.box.com/folder/449723997078", "hist_auto": True, "hist_sync": {}, "overrides": {}, "box_settings_url": SETTINGS_URL_DEFAULT,
                    "box_data_url": "https://guilingroup.app.box.com/folder/449715244614",
                    "box_hist_url": "https://guilingroup.app.box.com/folder/449716429232"}


# Settings can live in a shared Box folder: ONE file (any name) in that folder holds every setting. Only what is specific to THIS computer
# (folder paths, file signatures, sync state) stays in a small local file, and the pointer to the Box folder in ~/.commission_tracker.json.
LOCAL_KEYS = ("paths", "sigs", "hist_sync", "box_data_dir", "box_hist_dir", "box_notes_dir", "notes_file")
DEFAULT_SETTINGS_FILE = "commission_settings.json"
SETTINGS_URL = "https://guilingroup.app.box.com/folder/449721199175"


class BoxUnavailable(Exception):
    """Box settings are configured but cannot be read now (Box Drive not running / not signed in)."""


def boot_path() -> Path:
    import os
    return Path(os.environ.get("CT_BOOT") or (Path.home() / ".commission_tracker.json"))


def read_boot() -> dict:
    try:
        return json.loads(boot_path().read_text(encoding="utf-8")) if boot_path().exists() else {}
    except ValueError:
        return {}


def write_boot(**kw) -> dict:
    b = {**read_boot(), **kw}
    b = {k: v for k, v in b.items() if v not in (None, "")}
    boot_path().parent.mkdir(parents=True, exist_ok=True)
    boot_path().write_text(json.dumps(b, indent=1), encoding="utf-8")
    return b


def box_settings_file(boot: dict | None = None) -> Path | None:
    b = read_boot() if boot is None else boot
    d = (b.get("box_settings_dir") or "").strip().strip('"')
    return Path(d) / ((b.get("settings_file") or DEFAULT_SETTINGS_FILE).strip()) if d else None


def _write_json(path: Path, obj: dict):
    import os
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def load_settings(data_dir) -> dict:
    """Defaults < local file < the shared Box settings file (read on every call = at every start).
    Raises BoxUnavailable when Box settings are configured but the folder / file cannot be read: nothing old is shown instead."""
    f = Path(data_dir) / "settings.json"
    s = dict(SETTINGS_DEFAULT)
    local = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    bf = box_settings_file()
    if bf is None:
        s.update(local)
        return s
    s.update({k: v for k, v in local.items() if k in LOCAL_KEYS})
    if not bf.parent.is_dir():
        raise BoxUnavailable(f"The Box settings folder is not reachable: {bf.parent}")
    if not bf.is_file():
        raise BoxUnavailable(f"The settings file '{bf.name}' was not found in {bf.parent}")
    try:
        shared = json.loads(bf.read_text(encoding="utf-8"))
    except (ValueError, OSError) as e:
        raise BoxUnavailable(f"The settings file '{bf.name}' cannot be read ({e})")
    s.update({k: v for k, v in shared.items() if k not in LOCAL_KEYS})
    return s


def save_settings(data_dir, settings: dict):
    d = Path(data_dir)
    d.mkdir(parents=True, exist_ok=True)
    bf = box_settings_file()
    if bf is None:
        (d / "settings.json").write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
        return
    _write_json(d / "settings.json", {k: settings[k] for k in LOCAL_KEYS if k in settings})
    shared = {k: v for k, v in settings.items() if k not in LOCAL_KEYS}
    try:
        if json.loads(bf.read_text(encoding="utf-8")) == shared:
            return
    except (OSError, ValueError):
        pass
    _write_json(bf, shared)


def enable_box_settings(data_dir, folder: str, filename: str = "") -> str:
    """Start keeping the settings in a Box folder. The file is created from the current settings if it does not exist yet,
    otherwise its content is used as is. Returns 'created' or 'loaded'."""
    folder, filename = folder.strip().strip('"'), (filename or DEFAULT_SETTINGS_FILE).strip()
    if not Path(folder).is_dir():
        raise ValueError(f"Folder not found: {folder}")
    if not filename.lower().endswith(".json"):
        filename += ".json"
    current = load_settings(data_dir)
    f = Path(folder) / filename
    action = "loaded"
    if not f.is_file():
        _write_json(f, {k: v for k, v in current.items() if k not in LOCAL_KEYS})
        action = "created"
    write_boot(box_settings_dir=folder, settings_file=filename)
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    _write_json(Path(data_dir) / "settings.json", {k: v for k, v in current.items() if k in LOCAL_KEYS})   # local file keeps only this computer's own keys
    return action


def disable_box_settings(data_dir, current: dict | None = None):
    """Back to local settings only (the Box file is left untouched). `current` = the settings to keep; None = what can be read now."""
    if current is None:
        try:
            current = load_settings(data_dir)
        except BoxUnavailable:
            current = dict(SETTINGS_DEFAULT)
    write_boot(box_settings_dir="", settings_file="")
    boot = read_boot()
    boot.pop("box_settings_dir", None); boot.pop("settings_file", None)
    boot_path().write_text(json.dumps(boot, indent=1), encoding="utf-8")
    save_settings(data_dir, current)


def box_problems(settings: dict) -> list[str]:
    """Configured Box folders that cannot be reached now."""
    out = []
    for key, title in (("box_data_dir", "data"), ("box_hist_dir", "history sync"), ("box_notes_dir", "job notes")):
        d = (settings.get(key) or "").strip().strip('"')
        if d and not Path(d).is_dir():
            out.append(f"The Box {title} folder is not reachable: {d}")
    return out


# ---------------------------------------------------------------- export / import history (move between computers)
BUNDLE_FORMAT = "commission-history/1"
PAYOUT_FIELDS = ["job_no", "kind", "amount", "cycle", "salesperson", "note", "detail", "created_at", "paid_date"]


def export_bundle(conn, settings: dict | None = None) -> dict:
    """Everything that is long-term history in ONE portable dict (save as JSON): payouts, reverted payouts,
    'ignore change orders' choices and (optionally) the saved settings (excluded jobs, salespersons, tolerances)."""
    pay = [{k: r[k] for k in PAYOUT_FIELDS} for r in conn.execute("SELECT * FROM hist.payouts ORDER BY id")]
    rev = [{k: r[k] for k in PAYOUT_FIELDS + ["reverted_at", "reason"]} for r in conn.execute("SELECT * FROM hist.payouts_reverted ORDER BY id")]
    ign = [dict(r) for r in conn.execute("SELECT job_no,salesperson,created_at FROM hist.co_ignore ORDER BY created_at")]
    return {"format": BUNDLE_FORMAT, "exported_at": datetime.now().isoformat(timespec="seconds"),
            "payouts": pay, "reverted": rev, "co_ignore": ign,
            "co_skip": [dict(r) for r in conn.execute("SELECT job_no,co_id FROM hist.co_skip")], "settings": settings or {}}


def _check_bundle(b) -> dict:
    if not isinstance(b, dict) or b.get("format") != BUNDLE_FORMAT:
        raise ValueError("This is not a Commission Tracker history file (expected format "
                         f"'{BUNDLE_FORMAT}').")
    return b


def preview_bundle(conn, b: dict) -> dict:
    """What an import WOULD do. Nothing is written. A payout counts as 'same' if the job/kind/amount match;
    PREPAID/FINAL that already exist with a different amount are conflicts (never overwritten)."""
    b = _check_bundle(b)
    new, same, conflict, rows = 0, 0, [], []
    for p in b["payouts"]:
        ex = conn.execute("SELECT amount,cycle FROM hist.payouts WHERE job_no=? AND kind=?", (p["job_no"], p["kind"])).fetchall()
        if p["kind"] in (PREPAID, FINAL):
            if not ex:
                new += 1; status = "new"
            elif abs(ex[0]["amount"] - p["amount"]) < 0.005:
                same += 1; status = "already here"
            else:
                conflict.append(p); status = f"CONFLICT (this computer has {ex[0]['amount']:,.2f})"
        else:   # ADJUST rows can repeat: same = identical job/amount/cycle/created_at
            dup = conn.execute("SELECT 1 FROM hist.payouts WHERE job_no=? AND kind=? AND amount=? AND created_at=?",
                               (p["job_no"], p["kind"], p["amount"], p["created_at"])).fetchone()
            if dup:
                same += 1; status = "already here"
            else:
                new += 1; status = "new"
        rows.append({"Job": p["job_no"], "Type": p["kind"], "Amount": p["amount"], "Cycle": p["cycle"],
                     "Paid date": p["paid_date"], "Status": status})
    n_ign = len([x for x in b["co_ignore"] if not co_ignored(conn, x["job_no"], x["salesperson"])])
    return {"new": new, "same": same, "conflicts": conflict, "rows": rows, "co_ignore_new": n_ign,
            "reverted_total": len(b["reverted"]), "exported_at": b.get("exported_at")}


def import_bundle(conn, b: dict, replace: bool = False) -> dict:
    """Merge a history file into this computer (never overwrites or deletes). With replace=True ALL existing payments and
    reverted payments are deleted first, so the file becomes the whole history. payout_history.db is backed up first either way."""
    b = _check_bundle(b)
    backup = conn.data_dir / f"payout_history_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.db"
    conn.commit()
    src = sqlite3.connect(conn.data_dir / "payout_history.db")
    dst = sqlite3.connect(backup)
    src.backup(dst); dst.close(); src.close()
    removed = 0
    if replace:
        removed = conn.execute("SELECT COUNT(*) FROM hist.payouts").fetchone()[0]
        conn.execute("DELETE FROM hist.payouts")
        conn.execute("DELETE FROM hist.payouts_reverted")
    added = skipped = 0
    for p in b["payouts"]:
        if p["kind"] in (PREPAID, FINAL):
            if conn.execute("SELECT 1 FROM hist.payouts WHERE job_no=? AND kind=?", (p["job_no"], p["kind"])).fetchone():
                skipped += 1
                continue
        elif conn.execute("SELECT 1 FROM hist.payouts WHERE job_no=? AND kind=? AND amount=? AND created_at=?",
                          (p["job_no"], p["kind"], p["amount"], p["created_at"])).fetchone():
            skipped += 1
            continue
        conn.execute("""INSERT INTO hist.payouts(job_no,kind,amount,cycle,salesperson,note,detail,created_at,paid_date)
                        VALUES(?,?,?,?,?,?,?,?,?)""", tuple(p[k] for k in PAYOUT_FIELDS))
        added += 1
    rev_added = 0
    for r in b["reverted"]:
        if conn.execute("SELECT 1 FROM hist.payouts_reverted WHERE job_no=? AND kind=? AND amount=? AND created_at=? AND reverted_at=?",
                        (r["job_no"], r["kind"], r["amount"], r["created_at"], r["reverted_at"])).fetchone():
            continue
        conn.execute("""INSERT INTO hist.payouts_reverted(job_no,kind,amount,cycle,salesperson,note,detail,created_at,paid_date,reverted_at,reason)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?)""", tuple(r[k] for k in PAYOUT_FIELDS + ["reverted_at", "reason"]))
        rev_added += 1
    for x in b["co_ignore"]:
        set_co_ignore(conn, x["job_no"], x["salesperson"], True)
    for x in b.get("co_skip", []):
        set_co_skip(conn, x["job_no"], x["co_id"], True)
    conn.commit()
    export_history_csv(conn)
    return {"added": added, "skipped": skipped, "reverted_added": rev_added, "removed": removed, "backup": str(backup)}


# ---------------------------------------------------------------- sales report data (History → Actions → Export sales report)
def approved_cos(conn, jn: str) -> list[dict]:
    """Every APPROVED change order of a job (all creators), in CO-number order: [{'co_id','total_price','title'}]."""
    rows = [dict(r) for r in conn.execute("SELECT co_id,title,total_price,status FROM change_orders WHERE job_no=?", (jn,))
            if str(r["status"] or "").lower().startswith("approved")]
    rows.sort(key=lambda r: (int(r["co_id"]) if str(r["co_id"]).isdigit() else 10**9, str(r["co_id"])))
    return rows


def quarter_of(d: str) -> str:
    """'2026-10-29' -> 'Q4 2026'."""
    return f"Q{(int(d[5:7]) - 1) // 3 + 1} {d[:4]}"


def closing_month(d: str) -> str:
    """'2026-10-29' -> 'Oct pt2' (pt1 = 1-15, pt2 = 16-end), same wording as the manual sales report."""
    return f"{date(int(d[:4]), int(d[5:7]), 1).strftime('%b')} pt{1 if int(d[8:10]) <= 15 else 2}"


def sales_report_rows(conn, final_min=0.995) -> list[dict]:
    """One row per job for the sales report. Contract Amount is 0 when the job has none (new jobs).
    CLOSED = Jobsites status CLOSED, or a Final payment is in the history, or the job is paid in full (received >= final_min of contract + approved COs).
    First / Final payment date and the itemized payments come from the invoice file; the closing quarter/month come from the date of the LAST invoice payment."""
    pays: dict[str, list] = {}
    for r in conn.execute("SELECT job_no,client,date_paid,amount FROM invoice_payments ORDER BY date_paid, rowid"):
        pays.setdefault(r["job_no"], []).append(dict(r))
    finals = {r[0] for r in conn.execute("SELECT job_no FROM hist.payouts WHERE kind=?", (FINAL,))}
    q = """SELECT j.job_no,j.job_name,j.salesperson,js.contract,js.received,js.status
           FROM jobs j JOIN job_snapshots js ON js.job_no=j.job_no
           WHERE js.snapshot_id=(SELECT MAX(snapshot_id) FROM job_snapshots WHERE job_no=j.job_no) ORDER BY j.job_no DESC"""
    out = []
    for r in conn.execute(q):
        jn = r["job_no"]
        cos = approved_cos(conn, jn)
        contract = r["contract"] or 0.0
        total = contract + sum(x["total_price"] or 0.0 for x in cos)
        received = r["received"] or 0.0
        ip = pays.get(jn, [])
        closed = (str(r["status"]).strip().upper() == "CLOSED" or jn in finals
                  or (total > 0 and received / total >= final_min))
        final_d = ip[-1]["date_paid"] if (closed and ip) else None
        client = next((x["client"] for x in reversed(ip) if x["client"]), None)
        m = re.match(r"^\s*([A-Za-z]{0,4}\d{6})\s*[-–:]?\s*(.*)$", str(r["job_name"] or ""))
        out.append({"job_no": jn, "code": (m.group(1).upper() if m else jn), "rest": (m.group(2).strip() if m else ""),
                    "client": client, "designer": r["salesperson"], "contract": contract, "cos": [x["total_price"] or 0.0 for x in cos],
                    "received": received, "status": r["status"], "closed": closed,
                    "first_date": ip[0]["date_paid"] if ip else None, "final_date": final_d,
                    "items": [x["amount"] for x in ip],
                    "quarter": quarter_of(final_d) if final_d else None, "month": closing_month(final_d) if final_d else None})
    return out


# ---------------------------------------------------------------- Box Drive folders: data files + automatic history sync
def folder_sources(folder) -> dict[str, str]:
    """Pick the three source files inside a folder by name: Jobsites*.xlsx, ChangeOrders*.xlsx, Invoice*.xlsx (newest wins)."""
    found: dict[str, tuple[float, str]] = {}
    for f in Path(folder).glob("*.xls*"):
        n = f.name.lower().replace(" ", "")
        if n.startswith("~$") or not f.is_file():
            continue
        key = "js" if n.startswith("jobsites") else "co" if n.startswith("changeorder") else "jf" if n.startswith("invoice") else None
        if key and (key not in found or f.stat().st_mtime > found[key][0]):
            found[key] = (f.stat().st_mtime, str(f))
    return {k: v[1] for k, v in found.items()}


def find_box_folders(extra_roots=()) -> dict:
    """Look for the Box Drive folder on this computer: {'data': folder holding Jobsites/ChangeOrders/Invoices, 'hist': a 'History data' folder}."""
    import os
    home = Path.home()
    roots = [p for p in [*extra_roots, *home.glob("Box*"), home / "Box", Path(os.environ.get("BOX_ROOT", "") or ".")] if p.is_dir()]
    out: dict = {}
    for root in roots:
        base = len(root.parts)
        for dp, dn, _ in os.walk(root):
            if len(Path(dp).parts) - base > 6:
                dn[:] = []
                continue
            name = Path(dp).name.lower()
            if "data" not in out and len(folder_sources(dp)) >= 2:
                out["data"] = dp
            if "hist" not in out and name in ("history data", "history"):
                out["hist"] = dp
            if "settings" not in out and "setting" in name:
                out["settings"] = dp
            if "notes" not in out and "note" in name:
                out["notes"] = dp
    return out


HIST_FILE = "commission_history_latest.json"


def bundle_fingerprint(b: dict) -> str:
    """Hash of the real content of a history bundle (ignores export time and settings)."""
    import hashlib
    pay = sorted((p["job_no"], p["kind"], round(p["amount"], 2), p["cycle"], p.get("paid_date") or "", p["created_at"], p.get("note") or "")
                 for p in b["payouts"])
    rev = sorted((r["job_no"], r["kind"], round(r["amount"], 2), r["created_at"], r["reverted_at"]) for r in b["reverted"])
    ign = sorted((x["job_no"], norm(x["salesperson"])) for x in b["co_ignore"])
    skp = sorted((x["job_no"], str(x["co_id"])) for x in b.get("co_skip", []))
    return hashlib.sha1(json.dumps([pay, rev, ign, skp], sort_keys=True).encode()).hexdigest()


def _same(a, b):
    return (a["job_no"], a["kind"], round(a["amount"], 2), a["created_at"]) == (b["job_no"], b["kind"], round(b["amount"], 2), b["created_at"])


def _merge_bundle(conn, b: dict) -> dict:
    """Merge for the case where BOTH sides changed: reverts in the file are applied here (so a payment reverted elsewhere stays reverted),
    payments reverted on either side are not brought back, everything else missing is added. Nothing else is deleted."""
    local_rev = [dict(r) for r in conn.execute("SELECT * FROM hist.payouts_reverted")]
    for r in b["reverted"]:
        for row in conn.execute("SELECT * FROM hist.payouts WHERE job_no=? AND kind=?", (r["job_no"], r["kind"])).fetchall():
            if _same(row, r):
                conn.execute("DELETE FROM hist.payouts WHERE id=?", (row["id"],))
    conn.commit()
    keep = [p for p in b["payouts"] if not any(_same(p, r) for r in b["reverted"] + local_rev)]
    return import_bundle(conn, {**b, "payouts": keep})


def sync_history(conn, settings: dict) -> dict:
    """Keeps payout history in sync with a shared folder (a Box Drive folder) WITHOUT changing how history is stored on this computer
    (payout_history.db stays the master). The folder holds commission_history_latest.json (+ a dated copy per day in 'backup').
    Three-way rule using the fingerprint both sides had at the last sync:
      file missing -> write it; file unchanged & local changed -> write; local unchanged & file changed -> take the file; both changed -> merge, then write.
    Returns {'status': 'off'|'ok'|'error', 'action': ..., 'msg': ..., 'state': new settings['hist_sync']}."""
    import os
    folder = (settings.get("box_hist_dir") or "").strip().strip('"')
    state = dict(settings.get("hist_sync") or {})
    res = {"status": "off", "action": None, "msg": "", "state": state}
    if not folder or not settings.get("hist_auto", True):
        return res
    d = Path(folder)
    if not d.is_dir():
        return {**res, "status": "error", "msg": f"History folder not found: {folder}. Is Box Drive running and signed in?"}
    f = d / HIST_FILE
    try:
        local = export_bundle(conn)
        lfp = bundle_fingerprint(local)
        last = state.get("fp")
        ffp = None
        if f.exists():
            sig = f"{f.stat().st_mtime_ns}:{f.stat().st_size}"
            if state.get("file_sig") == sig and state.get("file_fp"):
                ffp = state["file_fp"]
            else:
                fb = _check_bundle(json.loads(f.read_text(encoding="utf-8")))
                ffp = bundle_fingerprint(fb)
        action = "none"
        if ffp is None:
            action = "push"
        elif ffp == lfp:
            action = "none"
        elif ffp == last:
            action = "push"
        elif lfp == last or (last is None and not local["payouts"] and not local["reverted"]):
            fb = _check_bundle(json.loads(f.read_text(encoding="utf-8")))
            conn.execute("DELETE FROM hist.co_ignore"); conn.execute("DELETE FROM hist.co_skip")
            import_bundle(conn, fb, replace=True)                     # makes a backup of payout_history.db first
            action = "pull"
        else:
            fb = _check_bundle(json.loads(f.read_text(encoding="utf-8")))
            _merge_bundle(conn, fb)
            action = "merge"
        if action in ("push", "merge"):
            local = export_bundle(conn)
            payload = json.dumps(local, ensure_ascii=False, indent=1)
            tmp = d / (HIST_FILE + ".tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, f)
            bk = d / "backup"
            bk.mkdir(exist_ok=True)
            (bk / f"commission_history_{datetime.now():%Y%m%d}.json").write_text(payload, encoding="utf-8")
            for old in sorted(bk.glob("commission_history_*.json"))[:-30]:
                old.unlink()
        lfp = bundle_fingerprint(export_bundle(conn))
        sig = f"{f.stat().st_mtime_ns}:{f.stat().st_size}" if f.exists() else None
        state = {"fp": lfp, "file_fp": lfp, "file_sig": sig, "at": datetime.now().isoformat(timespec="seconds")}
        msg = {"push": "History saved to the shared folder.", "pull": "History updated from the shared folder.",
               "merge": "History merged with the shared folder (both had changes).", "none": ""}[action]
        return {"status": "ok", "action": action, "msg": msg, "state": state}
    except Exception as e:
        return {**res, "status": "error", "msg": f"History sync failed: {e}"}


# ---------------------------------------------------------------- job notes (one note per job, kept in a shared Box folder when configured)
def notes_path(data_dir, settings: dict) -> Path:
    d = (settings.get("box_notes_dir") or "").strip().strip('"')
    name = (settings.get("notes_file") or "job_notes.json").strip() or "job_notes.json"
    return (Path(d) / name) if d else Path(data_dir) / "job_notes.json"


def load_notes(data_dir, settings: dict) -> dict:
    """{job_no: {'note', 'updated_at', 'log': [{'at','note'}]}}. Read fresh on every call (so a note written from another computer shows up)."""
    f = notes_path(data_dir, settings)
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        return {}


def set_note(data_dir, settings: dict, job: str, text: str) -> None:
    """Save the note of ONE job: the file is read again just before writing, so notes of other jobs written elsewhere are never lost.
    Every change is also kept in the job's 'log' (nothing is erased); an empty text clears the current note."""
    f = notes_path(data_dir, settings)
    f.parent.mkdir(parents=True, exist_ok=True)
    cur = load_notes(data_dir, settings)
    text = (text or "").strip()
    e = cur.get(job) or {"note": "", "log": []}
    if e.get("note", "") == text:
        return
    now_ = datetime.now().isoformat(timespec="seconds")
    e = {"note": text, "updated_at": now_, "log": [*e.get("log", []), {"at": now_, "note": text}]}
    cur[job] = e
    _write_json(f, cur)


def enable_notes_folder(data_dir, settings: dict, folder: str, filename: str = "") -> dict:
    """Move the job notes to a (Box) folder: the file is created if missing; notes kept locally so far are merged in (existing notes there win)."""
    folder, filename = folder.strip().strip('"'), (filename or "job_notes.json").strip()
    if not Path(folder).is_dir():
        raise ValueError(f"Folder not found: {folder}")
    if not filename.lower().endswith(".json"):
        filename += ".json"
    old = load_notes(data_dir, settings)
    new = {**settings, "box_notes_dir": folder, "notes_file": filename}
    cur = load_notes(data_dir, new)
    merged = {**old, **cur}
    _write_json(notes_path(data_dir, new), merged)
    return {"box_notes_dir": folder, "notes_file": filename, "notes": len(merged)}
