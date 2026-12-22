"""Invoices in the job Detail. Every file here is synthetic (made-up jobs, people and amounts), built inside the tests."""
import datetime as d
from pathlib import Path

import openpyxl
import pytest

from commission import core as c

HEAD = ["Job", "Title", "Status", "Total Price", "Amount Paid", "Invoice Balance", "Date Paid", "CreatedBy", "CreatedDate"]
JOB1, JOB2, JOB3 = "900001", "900002", "900003"
ROWS = [
    [f"GC{JOB1} - Sample One - X", "Final", "Unpaid", 600.5, 0, 600.5, None, "User B", d.datetime(2026, 3, 2, 9)],
    [f"GC{JOB1} - Sample One - X", "Deposit", "Paid", "$1,000.25", "1,000.25", 0, "1/15/2026 9:30 AM", "User A", "1/5/2026 8:00 AM"],
    [f"GC{JOB1} - Sample One - X", "Wrong one", "Void", 50, 50, 0, d.datetime(2026, 1, 20), "User A", d.datetime(2026, 2, 1)],
    [f"AGC{JOB2} Sample Two", "Deposit", "Paid", 200, 200, 0, d.datetime(2026, 1, 16), "User A", d.datetime(2026, 1, 10)],
]


@pytest.fixture
def conn(tmp_path):
    return c.connect(tmp_path / "data")


def xlsx(path, head, rows, before=()):
    wb = openpyxl.Workbook()
    for r in [*before, head, *rows]:
        wb.active.append(r)
    wb.save(path)
    return path


def seed_job(conn, jn):
    conn.execute("INSERT INTO jobs(job_no,job_name,salesperson) VALUES(?,?,?)", (jn, f"GC{jn} - Sample", "Sales A"))
    conn.execute("INSERT INTO job_snapshots(snapshot_id,job_no,invoiced,received,status,contract) VALUES(1,?,?,?,?,?)", (jn, 100, 300, "OPEN", 1000))
    conn.commit()


@pytest.mark.parametrize("change", [str, str.upper, str.lower, lambda h: h.replace(" ", ""), lambda h: f"  {h.replace(' ', '   ')} ",
                                    lambda h: h.replace("Created", "Created ")])
def test_header_variants_give_the_same_result(conn, tmp_path, change):
    c.ingest_job_filter(conn, xlsx(tmp_path / "Invoices.xlsx", [change(h) for h in HEAD], ROWS, before=[["Invoices export"], []]))
    inv = c.job_invoices(conn, JOB1)
    assert inv[0] == {"title": "Deposit", "status": "Paid", "total_price": 1000.25, "amount_paid": 1000.25, "balance": 0,
                      "date_paid": "2026-01-15", "created_by": "User A", "created_date": "2026-01-05"}
    assert c.invoice_paid_in_cycle(conn, "2026-01-A") == {JOB1: 1000.25}


def test_job_matching_order_void_and_totals(conn, tmp_path):
    c.ingest_job_filter(conn, xlsx(tmp_path / "Invoices.xlsx", HEAD, ROWS + [["no job number", "x", "Paid", 9, 9, 0, None, "", None]]))
    inv = c.job_invoices(conn, JOB1)
    assert [x["title"] for x in inv] == ["Deposit", "Wrong one", "Final"]                     # oldest created first
    assert [x["status"] for x in inv] == ["Paid", "Void", "Unpaid"]                           # void stays visible
    assert inv[2]["date_paid"] is None
    assert c.invoice_totals(inv) == {"total_price": 1650.75, "amount_paid": 1050.25, "balance": 600.5}
    assert [x["title"] for x in c.job_invoices(conn, JOB2)] == ["Deposit"]
    assert c.job_invoices(conn, JOB3) == []


def test_pay_cycles_and_filter_still_use_only_valid_payments(conn, tmp_path):
    r = c.ingest_job_filter(conn, xlsx(tmp_path / "Invoices.xlsx", HEAD, ROWS))
    assert r["payments"] == 2                                                                 # unpaid and void are not payments
    assert c.invoice_cycles(conn) == ["2026-01-B", "2026-01-A"]
    assert c.invoice_paid_in_cycle(conn, "2026-01-B") == {JOB2: 200}
    assert c.invoice_jobs(conn, None) == {JOB1, JOB2}


def test_sales_report_closing_month_from_new_export(conn, tmp_path):
    seed_job(conn, JOB2)
    conn.execute("UPDATE job_snapshots SET status='CLOSED'")
    c.ingest_job_filter(conn, xlsx(tmp_path / "Invoices.xlsx", HEAD, ROWS))
    assert c.sales_report_rows(conn)[0]["month"] == "Jan pt2"


def test_old_files_without_the_new_columns(conn, tmp_path):
    old = xlsx(tmp_path / "InvoicePayments.xlsx", ["Job", "Client", "Invoice", "Date paid", "Payment amount", "Status"],
               [[f"GC{JOB1} - Sample", "Client A", "i1", d.datetime(2026, 1, 3), 75, "Paid"]])
    c.ingest_job_filter(conn, old)
    pay = dict(conn.execute("SELECT client,invoice,amount FROM invoice_payments").fetchone())
    assert pay == {"client": "Client A", "invoice": "i1", "amount": 75}
    inv = c.job_invoices(conn, JOB1)
    assert len(inv) == 1 and inv[0]["status"] == "Paid" and inv[0]["date_paid"] == "2026-01-03"
    assert inv[0]["title"] is None and inv[0]["created_date"] is None
    assert c.invoice_totals(inv) == {"total_price": None, "amount_paid": None, "balance": None}
    c._wipe_source(conn, "jf")
    c.ingest_job_filter(conn, xlsx(tmp_path / "jobs.xlsx", ["Job Name"], [[f"GC{JOB1} - Sample"]]))     # job-only filter file
    assert c.job_invoices(conn, JOB1) == [] and c.invoice_jobs(conn, "2026-01-A") == {JOB1}


def test_sync_rereads_files_of_the_previous_build_once(conn, tmp_path):
    f = xlsx(tmp_path / "Invoices.xlsx", HEAD, ROWS)
    old = {"paths": {"jf": str(f)}, "sigs": {"jf": f"{f}|{c._sig(f)}|v2"}}
    res = c.sync_sources(conn, old)
    assert "jf" in res["loaded"] and len(c.job_invoices(conn, JOB1)) == 3
    assert c.sync_sources(conn, {**old, "sigs": res["sigs"]})["loaded"] == {}
    c.sync_sources(conn, {**old, "sigs": res["sigs"]}, force=True)
    assert len(c.job_invoices(conn, JOB1)) == 3                                               # replaced, not added twice
    c.sync_sources(conn, {"paths": {}, "sigs": res["sigs"]})
    assert c.job_invoices(conn, JOB1) == []


# ---- the screen: the Detail functions of app.py run on a synthetic database
SCREEN = '''
import ast, os
import pandas as pd, streamlit as st
from pathlib import Path
from commission import core as c
conn = c.connect(os.environ["CT_T_DIR"])
label = c.cycle_label
tree = ast.parse(Path(os.environ["CT_T_APP"]).read_text(encoding="utf-8"))
names = ("co_table", "invoice_table", "show_job_detail")
exec(compile(ast.Module([n for n in tree.body if getattr(n, "name", "") in names], []), "app.py", "exec"))
show_job_detail(os.environ["CT_T_JOB"], invoices=os.environ["CT_T_INV"] == "1")
'''


def screen(monkeypatch, tmp_path, jn, invoices="1"):
    from streamlit.testing.v1 import AppTest
    for k, v in {"DIR": tmp_path / "data", "APP": Path(__file__).parent.parent / "app.py", "JOB": jn, "INV": invoices}.items():
        monkeypatch.setenv(f"CT_T_{k}", str(v))
    at = AppTest.from_string(SCREEN).run(timeout=60)
    assert not at.exception
    return at


def test_detail_screen(conn, tmp_path, monkeypatch):
    seed_job(conn, JOB1), seed_job(conn, JOB3)
    c.ingest_job_filter(conn, xlsx(tmp_path / "Invoices.xlsx", HEAD, ROWS))
    at = screen(monkeypatch, tmp_path, JOB1)
    heads = [m.value for m in at.markdown]
    assert heads.index("**Change Orders**") < heads.index("**Invoices**") < heads.index("**Payment history**")
    df = at.dataframe[0].value
    assert list(df.columns) == ["Title", "Status", "Total Price", "Amount Paid", "Invoice Balance", "Date Paid", "CreatedBy", "CreatedDate"]
    assert list(df.iloc[0]) == ["Deposit", "Paid", "1,000.25", "1,000.25", "0.00", "2026-01-15", "User A", "2026-01-05"]
    assert list(df.iloc[-1]) == ["TOTAL", "", "1,650.75", "1,050.25", "600.50", "", "", ""]
    at = screen(monkeypatch, tmp_path, JOB3)
    assert "No invoices found for this job in the Invoices file." in [x.value for x in at.caption]
    assert "**Invoices**" not in [m.value for m in screen(monkeypatch, tmp_path, JOB1, "0").markdown]   # other pages: unchanged
