"""Tests chạy trên 3 file THẬT trong tests/real_data (không có số liệu tự tạo).
Các số kỳ vọng lấy từ file Comission_Jack_Oct_1-15.xlsx do bạn tính tay."""
import datetime as d
import json
import warnings
from pathlib import Path

import openpyxl
import pytest

from commission import core as c

warnings.filterwarnings("ignore")
import os
REAL = Path(os.environ.get("CT_REAL_DATA") or Path(__file__).parent / "real_data")      # the real company files are NOT in the repository
JOBSITES, CO, COMM = REAL / "Jobsites.xlsx", REAL / "ChangeOrders.xlsx", REAL / "Comission_Jack_Oct_1-15.xlsx"
pytestmark = pytest.mark.skipif(not COMM.exists(), reason="thiếu file thật trong tests/real_data")


@pytest.fixture(scope="session")
def JOBSITES_NEW(tmp_path_factory):
    """Bản sao của Jobsites thật + cột 'Contract Price' (copy từ Amount Invoiced) - CHỈ để thử cấu trúc cột mới."""
    wb = openpyxl.load_workbook(JOBSITES)
    ws = wb.worksheets[0]
    hdr = [c.value for c in ws[2]]
    col = len(hdr) + 1
    ws.cell(2, col, "Contract Price")
    for r in range(3, ws.max_row + 1):
        ws.cell(r, col, ws.cell(r, hdr.index("Amount Invoiced") + 1).value)
    out = tmp_path_factory.mktemp("js") / "Jobsites_new.xlsx"
    wb.save(out)
    return out


@pytest.fixture
def conn(tmp_path):
    return c.connect(tmp_path / "data")


def comm_sheet():
    return openpyxl.load_workbook(COMM, data_only=True).worksheets[0]


# ---- công thức đối chiếu với file hoàn thành thật
def test_prepay_formula_matches_every_real_row():
    ws, n = comm_sheet(), 0
    for r in range(2, 57):
        job, amount, rate, half = (ws.cell(r, k).value for k in (1, 5, 6, 8))
        if isinstance(job, int) and rate == 0.1 and isinstance(half, (int, float)):
            assert c.prepay_amount(amount, rate) == pytest.approx(half, abs=0.006), job
            n += 1
    assert n > 30


def test_final_columns_match_every_excel_column_real_rows():     # rows 60-61, full precision
    ws = comm_sheet()
    for r in (60, 61):
        f, h, rate, paid, fee = (ws.cell(r, k).value for k in (6, 8, 10, 12, 13))
        v = c.final_calc(f, rate, h, paid, fee)
        for key, col in (("tax", 7), ("net", 9), ("total_commission", 11), ("balance", 14)):
            assert v[key] == pytest.approx(ws.cell(r, col).value, abs=1e-6), (r, key)


def test_cascade_edit_one_column_like_excel():
    base = c.final_calc(43320.42, 0.10, 9500, 1691.021)
    e = c.cascade_final({**base, "final_payment": 40000}, "final_payment")        # tax follows final x 4%
    assert e["tax"] == pytest.approx(1600) and e["net"] == pytest.approx(40000 - 1600 - 9500)
    e = c.cascade_final({**base, "tax": 1000}, "tax")                              # manual tax kept
    assert e["tax"] == 1000 and e["balance"] == pytest.approx((43320.42 - 1000 - 9500) * .1 - 1691.021)
    e = c.cascade_final({**base, "total_commission": 3000}, "total_commission")    # override total
    assert e["net"] == base["net"] and e["balance"] == pytest.approx(3000 - 1691.021)
    e = c.cascade_final({**base, "balance": 1234.5}, "balance")                    # override balance only
    assert e["balance"] == 1234.5 and e["total_commission"] == base["total_commission"]
    e = c.cascade_final({**base, "fee": 50}, "fee")                                # như Excel: phí không trừ vào Balance
    assert e["fee"] == 50 and e["balance"] == pytest.approx(base["balance"])


def test_final_adams_matches_real_row():          # row 60: Neil Adams 268041
    ws = comm_sheet()
    f, co, rate, paid, balance = (ws.cell(60, k).value for k in (6, 8, 10, 12, 14))
    assert c.final_calc(f, rate, co, paid)["balance"] == pytest.approx(balance, abs=0.01)


def test_change_orders_and_final_chang_match_real_rows(conn):   # row 66: Tommy Chang 268005
    c.ingest_change_orders(conn, CO)
    ws = comm_sheet()
    all_approved = sum(r["total_price"] for r in conn.execute(
        "SELECT total_price FROM change_orders WHERE job_no='268005' AND status LIKE 'Approved%'"))
    assert all_approved == pytest.approx(c.to_num(ws["H66"].value), abs=0.01)           # 16,118.37
    ded = c.deducted_change_orders(conn, "268005", "Jack Yarbrough")
    assert ded == pytest.approx(c.to_num(ws["S66"].value), abs=0.01)                    # 1,785.00 (CO của Carina)
    calc = c.final_calc(ws["P66"].value, c.to_num(ws["U66"].value), ded, c.to_num(ws["W66"].value))
    assert calc["total_commission"] == pytest.approx(c.to_num(ws["V66"].value), abs=0.01)
    assert calc["balance"] == pytest.approx(ws["Y66"].value, abs=0.01)                  # 1,425.97


# ---- quy tắc thuần (giá trị biên)
@pytest.mark.parametrize("pct,pre,fin,exp", [
    (None, False, False, "NO_INVOICE"), (0.30, False, False, "WAITING"), (0.48, False, False, "READY_50"),
    (0.52, False, False, "READY_50"), (0.521, False, False, "MISSED_50"), (0.60, True, False, "PREPAID"),
    (0.995, True, False, "READY_FINAL"), (1.0, False, False, "READY_FINAL"), (0.994, False, False, "MISSED_50"), (1.0, True, True, "FINAL_PAID")])
def test_classify(pct, pre, fin, exp):
    assert c.classify(pct, pre, fin) == exp


def test_cycles():
    assert c.cycle_of(d.date(2026, 10, 15)) == "2026-10-A" and c.cycle_of(d.date(2026, 10, 16)) == "2026-10-B"
    assert c.cycle_label("2026-10-B") == "Oct 16-31, 2026"


# ---- lịch sử / upload (dùng 2 dòng thật của Jobsites.xlsx)
def test_history_is_separate_file_and_write_once(conn, JOBSITES_NEW):
    r = c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    assert r["rows"] == 2 and (conn.data_dir / "payout_history.db").exists()
    assert {x["job_no"] for x in c.job_overview(conn)} == {"235001", "235002"}
    row = {x["job_no"]: x for x in c.job_overview(conn)}["235001"]
    c.record_payout(conn, "235001", c.PREPAID, 123.45, "2026-10-A", note="điều chỉnh tay")   # số tiền tự chọn
    with pytest.raises(ValueError):
        c.record_payout(conn, "235001", c.PREPAID, 1, "2026-10-B")
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-B")                                          # upload lại
    after = {x["job_no"]: x for x in c.job_overview(conn)}["235001"]
    assert after["prepaid_amount"] == 123.45 and after["prepaid_cycle"] == "2026-10-A"
    assert len((conn.data_dir / "payout_history.csv").read_text(encoding="utf-8-sig").splitlines()) == 2  # header + 1
    assert [s["cycle"] for s in c.snapshots_list(conn)] == ["2026-10-B"]      # chỉ giữ lần upload mới nhất


def test_exclude_and_salesperson_filters(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    assert [x["job_no"] for x in c.job_overview(conn, excluded={"235001"})] == ["235002"]
    assert len(c.job_overview(conn, excluded={"235001"}, include_excluded=True)) == 2
    assert c.job_overview(conn, salespersons=["Jack Yarbrough"]) == []
    assert len(c.job_overview(conn, salespersons=["Brian Tran", "Jack Yarbrough"])) == 2


def test_settings_roundtrip(tmp_path):
    assert c.load_settings(tmp_path)["excluded_jobs"] == []
    c.save_settings(tmp_path, {**c.load_settings(tmp_path), "excluded_jobs": ["235001"], "salespersons": ["Brian Tran"]})
    s = c.load_settings(tmp_path)
    assert s["excluded_jobs"] == ["235001"] and s["salespersons"] == ["Brian Tran"] and s["tol"] == 0.02


def test_job_at_100_without_prepay_goes_to_final_with_zero_paid_portion(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    r = {x["job_no"]: x for x in c.job_overview(conn)}["235001"]
    assert r["state"] == "READY_FINAL" and r["calc"]["already_paid"] == 0
    assert r["suggested"] == pytest.approx(r["calc"]["total_commission"])      # nothing paid yet: Balance = full Total
    assert r["prepay_suggested"] > 0                                             # also offered in the 50% table
    c.record_payout(conn, "235001", c.FINAL, r["suggested"], "2026-10-A")
    assert {x["job_no"]: x for x in c.job_overview(conn)}["235001"]["state"] == "FINAL_PAID"


def test_history_keeps_breakdown_and_prepaid_contract(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    c.record_payout(conn, "235001", c.PREPAID, 276.19, "2026-10-A", detail={"contract": 5523.79, "rate": 0.1})
    p = c.payouts_for(conn)[0]
    assert c.flatten_detail(p)["contract"] == 5523.79
    legacy = {"kind": c.PREPAID, "amount": 100.0, "detail": '{"rate": 0.1}'}          # older record without contract
    assert c.flatten_detail(legacy)["contract"] == 2000.0
    calc = c.final_calc(8000, 0.1, 500, 276.19)
    c.record_payout(conn, "235001", c.FINAL, calc["balance"], "2026-10-B", "ghi chú", {**calc, "suggested": calc["balance"]})
    f = [x for x in c.payouts_for(conn) if x["kind"] == c.FINAL][0]
    fl = c.flatten_detail(f)
    assert fl["change_orders"] == 500 and fl["tax"] == pytest.approx(320) and f["amount"] == round(calc["balance"], 2)
    assert "total_commission" in (conn.data_dir / "payout_history.csv").read_text(encoding="utf-8-sig").splitlines()[0]


def test_final_table_edits_recalculate_like_excel():
    import pandas as pd
    from commission.finaltable import FIN_MAP, apply_edits
    ws = comm_sheet()                                                       # Neil Adams, dòng 60 thật
    f, h, rate, paid = (ws.cell(60, k).value for k in (6, 8, 10, 12))
    v = c.final_calc(f, rate, h, paid)
    df = pd.DataFrame([{col: v[k] for col, k in FIN_MAP.items()}])
    apply_edits(df, {0: {"Change Orders": 0.0}})                            # bỏ CO 9,500
    assert df.at[0, "Net Contract"] == pytest.approx(f - f * 0.04) and df.at[0, "Balance"] == pytest.approx((f - f * .04) * rate - paid)
    apply_edits(df, {0: {"Balance": 2000.0}})                               # ghi đè Balance
    assert df.at[0, "Balance"] == 2000.0 and df.at[0, "Net Contract"] == pytest.approx(f - f * 0.04)
    apply_edits(df, {0: {"Card/Loan fee": 25.0}})                           # phí chỉ để tham khảo, Balance = Total - Paid
    assert df.at[0, "Balance"] == pytest.approx(df.at[0, "Total Commission"] - paid)


def test_change_order_detail_real_job_246101(conn):
    c.ingest_change_orders(conn, CO)
    det = c.change_order_detail(conn, "246101", "Jack Yarbrough")
    assert len(det) >= 4
    ded = sum(d["total_price"] for d in det if d["treatment"].startswith("Deducted"))
    keep = sum(d["total_price"] for d in det if d["treatment"].startswith("Kept"))
    assert ded == pytest.approx(c.deducted_change_orders(conn, "246101", "Jack Yarbrough")) == pytest.approx(425.0)
    assert keep == pytest.approx(2806.0)                    # 0 + 3756 - 950, đều do Jack tạo
    assert all(d["treatment"].startswith("Ignored") for d in det if not d["status"].lower().startswith("approved"))


def test_old_jobsites_without_contract_price_is_rejected(conn):
    with pytest.raises(ValueError, match="Contract Price"):
        c.ingest_jobsites(conn, JOBSITES, "2026-10-A")


def test_contract_price_is_the_project_total_not_amount_invoiced(conn, tmp_path):
    wb = openpyxl.load_workbook(JOBSITES)
    ws = wb.worksheets[0]
    hdr = [x.value for x in ws[2]]
    ws.cell(2, len(hdr) + 1, "Contract Price")
    ws.cell(3, len(hdr) + 1, 20000)                       # khác Amount Invoiced (5523.79) và Payments Received (18397.49)
    ws.cell(4, len(hdr) + 1, None)
    f = tmp_path / "js.xlsx"; wb.save(f)
    c.ingest_jobsites(conn, f, "2026-10-A")
    r = {x["job_no"]: x for x in c.job_overview(conn)}
    assert r["235001"]["contract"] == 20000
    assert r["235001"]["pct"] == pytest.approx(18397.49 / 20000)     # không dùng Amount Invoiced
    assert r["235002"]["state"] == "NO_INVOICE"


def test_jobs_without_contract_reasons(conn, tmp_path):
    wb = openpyxl.load_workbook(JOBSITES)
    ws = wb.worksheets[0]
    n = len([x.value for x in ws[2]])
    ws.cell(2, n + 1, "Contract Price")
    ws.cell(3, n + 1, 5000)                    # 235001 có giá, 235002 để trống
    f = tmp_path / "a.xlsx"; wb.save(f)
    res = c.ingest_jobsites(conn, f, "2026-10-A")
    assert res["blank_contract_price"] == 1 and res["with_contract_price"] == 1
    assert [(x["job_no"], x["reason"][:2]) for x in c.jobs_without_contract(conn)] == [("235002", "Co")]
    ws.delete_rows(4)                           # file sau không còn job 235002
    g = tmp_path / "b.xlsx"; wb.save(g)
    c.ingest_jobsites(conn, g, "2026-10-B")
    assert c.jobs_without_contract(conn)[0]["reason"].startswith("Not in the latest")


# 6 dòng Closing Jobs thật do user gửi (ảnh Excel, 2026-11-03): F, G(thuế), H(CO), I(net), rate, K(total), L(paid), N(balance)
EXCEL_ROWS = [("268055", 17664.05, 706.56, 2731.50, 14225.99, .10, 1422.60, 749.20, 673.40),
              ("268081", 42782.54, 1711.30, 0, 41071.24, .10, 4107.12, 2139.13, 1968.00),
              ("268060", 88590.03, 3543.60, 4223.70, 80822.73, .10, 8082.27, 4413.99, 3668.28),
              ("268074", 28654.45, 1146.18, 1257.50, 26250.77, .10, 2625.08, 1337.60, 1287.48),
              ("268063", 56323.70, 2252.95, 1825.00, 52245.75, .10, 5224.58, 2724.94, 2499.64),
              ("268082", 21579.20, 863.17, 0, 20716.03, .10, 2071.60, 1081.36, 990.24),
              ("246094", 118961.00, 4758.44, 0, 114202.56, .10, 11420.26, 5438.05, 5982.21)]   # ảnh Excel ngày 11-03, công thức =K-L


@pytest.mark.parametrize("job,F,G,H,I,rate,K,L,N", EXCEL_ROWS)
def test_final_matches_user_excel_rows(job, F, G, H, I, rate, K, L, N):
    v = c.final_calc(F, rate, H, L)
    assert v["tax"] == pytest.approx(G, abs=0.01) and v["net"] == pytest.approx(I, abs=0.01)
    assert v["total_commission"] == pytest.approx(K, abs=0.01) and v["balance"] == pytest.approx(N, abs=0.02)


def test_job_info_has_dates_from_real_files(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    c.ingest_change_orders(conn, CO, "2026-10-A")
    i = c.job_info(conn, "235001")
    assert i["created_date"] == "2023-05-15" and i["job_type"] == "Kitchen" and i["salesperson"] == "Brian Tran"
    assert i["contract"] == 5523.79 and i["received"] == 18397.49
    co = c.change_order_detail(conn, "268100", None)[0]           # CO thật: tạo 2026-10-30, trạng thái đổi 2026-10-30
    assert co["created_date"] == "2026-10-30" and co["status_date"] == "2026-10-30"
    ap = [x for x in c.change_order_detail(conn, "268005", "Jack Yarbrough") if x["status"].startswith("Approved")]
    assert ap and all(x["created_date"] and x["status_date"] for x in ap)


def test_to_date_formats():
    assert c.to_date("6/18/2024 6:23 AM") == "2024-06-18" and c.to_date("9/18/2025") == "2025-09-18"
    assert c.to_date(datetime_ := __import__("datetime").datetime(2023, 5, 15, 10, 19)) == "2023-05-15"
    assert c.to_date("") is None and c.to_date("abc") is None


def test_old_db_gets_new_columns(tmp_path):
    import sqlite3
    d = tmp_path / "old"; d.mkdir()
    o = sqlite3.connect(d / "commission.db")
    o.executescript("CREATE TABLE jobs(job_no TEXT PRIMARY KEY, job_name TEXT, salesperson TEXT, rate REAL NOT NULL DEFAULT 0.10);"
                    "CREATE TABLE change_orders(job_no TEXT, co_id TEXT, title TEXT, total_price REAL, status TEXT, created_by TEXT, snapshot_id INTEGER, PRIMARY KEY(job_no, co_id));")
    o.close()
    conn = c.connect(d)
    assert {"created_date", "job_type", "project_manager"} <= {r["name"] for r in conn.execute("PRAGMA table_info(jobs)")}
    assert {"created_date", "status_date"} <= {r["name"] for r in conn.execute("PRAGMA table_info(change_orders)")}


BOOK2 = REAL / "Book2.xlsx"


def _seed_job(conn, jn, name, sp, received, contract=None):
    """Dựng job + dữ liệu thu tiền với số lấy từ Excel của user (chỉ để test)."""
    conn.execute("INSERT OR REPLACE INTO jobs(job_no,job_name,salesperson) VALUES(?,?,?)", (jn, name, sp))
    conn.execute("INSERT INTO snapshots(kind,filename,stored_path,uploaded_at,cycle,rows) VALUES('jobsites','x','x','x','2026-10-A',1)")
    sid = conn.execute("SELECT MAX(id) FROM snapshots").fetchone()[0]
    conn.execute("INSERT INTO job_snapshots(snapshot_id,job_no,received,contract,status) VALUES(?,?,?,?,'OPEN')", (sid, jn, received, contract))
    conn.commit()


@pytest.mark.skipif(not BOOK2.exists(), reason="thiếu Book2.xlsx")
def test_read_book2_paid_portion_and_rate():
    items = c.read_paid_history(BOOK2)
    assert len(items) == 59 and len({i["job_no"] for i in items}) == 59
    by = {i["job_no"]: i for i in items}
    assert by["257002"]["paid_portion"] == 1372.75 and by["257002"]["ref_50"] == 2745.5          # 'AGC257002'
    assert by["268081"]["paid_portion"] == pytest.approx(2139.127) and by["268081"]["rate"] == 0.1
    assert [by[j]["rate"] for j in ("268094", "268092", "268037")] == [0.05, 0.05, 0.05]
    assert by["257139"]["rate"] is None and by["257139"]["paid_portion"] == 0


@pytest.mark.skipif(not BOOK2.exists(), reason="thiếu Book2.xlsx")
def test_import_prepaid_from_paid_portion_and_final_auto_computed(conn):
    _seed_job(conn, "268081", "Yi Huang", "Jack Yarbrough", 42782.54)                 # Excel: Final Payment 42,782.54
    _seed_job(conn, "268055", "Matthew Poland", "Dean Corbin", 17664.05)              # Excel: Final Payment 17,664.05
    conn.execute("INSERT INTO change_orders(job_no,co_id,title,total_price,status,created_by) "
                 "VALUES('268055','1','CO','2731.5','Approved on 4-1','Người khác')")    # Excel: Change Orders 2,731.50
    conn.commit()
    items = [i for i in c.read_paid_history(BOOK2) if i["job_no"] in ("268081", "268055", "268113")]
    res = c.import_paid_history(conn, items, "2026-10-A", "Book2.xlsx", "2026-10-20")
    pays = {(p["job_no"], p["kind"]): p for p in c.payouts_for(conn)}
    assert pays[("268081", c.PREPAID)]["amount"] == pytest.approx(2139.13, abs=0.01)  # = Paid Portion, không phải cột Paid 50%
    assert pays[("268081", c.FINAL)]["amount"] == pytest.approx(1968.00, abs=0.01)    # Balance Excel
    assert pays[("268055", c.PREPAID)]["amount"] == pytest.approx(749.20, abs=0.01)
    assert pays[("268055", c.FINAL)]["amount"] == pytest.approx(673.40, abs=0.01)     # Balance Excel
    assert pays[("268081", c.FINAL)]["paid_date"] == "2026-10-20"
    assert ("268113", c.PREPAID) in pays and ("268113", c.FINAL) not in pays and res["final_pending"] == ["268113"]
    assert c.adjustments(conn) == []                                                   # Final tự tính khớp công thức nên không lệch


@pytest.mark.skipif(not BOOK2.exists(), reason="thiếu Book2.xlsx")
def test_import_rate_from_ratio_reimport_fills_final_and_never_overwrites(conn):
    _seed_job(conn, "268094", "x", "Dean Corbin", 100000.0)
    items = [i for i in c.read_paid_history(BOOK2) if i["job_no"] in ("268094", "268112")]
    r1 = c.import_paid_history(conn, items, "2026-10-A")
    assert r1["rate_set"] == [("268094", 0.05)] and r1["final_pending"] == ["268112"]
    assert c.job_overview(conn, include_excluded=True)[0]["rate"] == 0.05
    f = [p for p in c.payouts_for(conn) if p["job_no"] == "268094" and p["kind"] == c.FINAL][0]["amount"]
    assert f == pytest.approx((100000 * 0.96) * 0.05 - 5259.7185, abs=0.01)           # rate 5%
    _seed_job(conn, "268112", "y", "Jack Yarbrough", 5000.0)                           # sau đó có Jobsites
    r2 = c.import_paid_history(conn, items, "2026-10-B")
    assert [(j, k) for j, k, _ in r2["recorded"]] == [("268112", c.FINAL)] and len(r2["skipped"]) == 3 and r2["final_pending"] == []
    assert len(c.payouts_for(conn)) == 4


@pytest.mark.skipif(not BOOK2.exists(), reason="thiếu Book2.xlsx")
def test_remove_imported_backs_up_and_keeps_manual_payouts(conn):
    _seed_job(conn, "268081", "Yi Huang", "Jack Yarbrough", 42782.54)
    _seed_job(conn, "235001", "z", "Brian Tran", 100.0)
    c.record_payout(conn, "235001", c.PREPAID, 50.0, "2026-10-A")                      # khoản ghi tay
    c.import_paid_history(conn, [i for i in c.read_paid_history(BOOK2) if i["job_no"] == "268081"], "2026-10-A")
    assert c.imported_count(conn) == 2
    res = c.remove_imported(conn)
    assert res["removed"] == 2 and Path(res["backup"]).exists()
    assert [(p["job_no"], p["kind"]) for p in c.payouts_for(conn)] == [("235001", c.PREPAID)]
    assert len((conn.data_dir / "payout_history.csv").read_text(encoding="utf-8-sig").splitlines()) == 2


def test_imported_job_is_final_paid_not_offered_again(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    c.import_paid_history(conn, [{"job_no": "235001", "label": "x", "paid_portion": 100.0, "ref_50": 200.0, "rate": 0.1}], "2026-10-A")
    r = {x["job_no"]: x for x in c.job_overview(conn)}["235001"]
    assert r["state"] == "FINAL_PAID" and r["prepaid_amount"] == 100.0 and r["final_amount"] is not None


def test_search_where_and_payment_info(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    r = c.search_jobs(conn, "walnut")                                   # tên khách, không phân biệt hoa thường
    assert [x["job_no"] for x in r] == ["235001"] and r[0]["prepaid"] is None and r[0]["where"].startswith("100% reached")
    assert [x["job_no"] for x in c.search_jobs(conn, "235")] == ["235001", "235002"]
    assert len(c.search_jobs(conn, "brian tran")) == 2                  # tìm theo salesperson
    c.record_payout(conn, "235001", c.PREPAID, 276.19, "2026-10-A", paid_date="2026-10-14")
    x = c.search_jobs(conn, "235001")[0]
    assert x["prepaid"]["amount"] == 276.19 and x["prepaid"]["paid_date"] == "2026-10-14" and x["final"] is None
    assert x["where"].startswith("100% reached")     # đã trả 50% và thu >= 99.5% hợp đồng
    assert "EXCLUDED" in c.search_jobs(conn, "235001", excluded={"235001"})[0]["where"]
    assert c.search_jobs(conn, "   ") == [] and c.search_jobs(conn, "zzzz") == []


@pytest.mark.skipif(not BOOK2.exists(), reason="thiếu Book2.xlsx")
def test_search_job_only_in_history_and_import_date(conn):
    c.import_paid_history(conn, c.read_paid_history(BOOK2), "2026-10-A", "Book2.xlsx", "2026-10-20")
    r = c.search_jobs(conn, "268081")                                   # chưa có trong Jobsites: mới có Prepaid
    assert len(r) == 1 and r[0]["in_jobsites"] is False and r[0]["where"].startswith("50% paid")
    assert r[0]["prepaid"]["paid_date"] == "2026-10-20" and r[0]["prepaid"]["amount"] == pytest.approx(2139.13, abs=0.01)
    assert "paid_date" in (conn.data_dir / "payout_history.csv").read_text(encoding="utf-8-sig").splitlines()[0]


def test_old_history_file_gets_paid_date(tmp_path):
    import sqlite3
    d = tmp_path / "old"; d.mkdir()
    h = sqlite3.connect(d / "payout_history.db")
    h.executescript("CREATE TABLE payouts(id INTEGER PRIMARY KEY AUTOINCREMENT, job_no TEXT NOT NULL, kind TEXT NOT NULL,"
                    "amount REAL NOT NULL, cycle TEXT NOT NULL, salesperson TEXT, note TEXT, detail TEXT, created_at TEXT NOT NULL);"
                    "INSERT INTO payouts(job_no,kind,amount,cycle,created_at) VALUES('1','PREPAID_50',10,'2026-10-A','2026-10-01T00:00:00');")
    h.close()
    conn = c.connect(d)
    p = c.payouts_for(conn)[0]
    assert p["amount"] == 10 and p["paid_date"] is None                  # lịch sử cũ giữ nguyên, ngày trả trống
    c.record_payout(conn, "2", c.PREPAID, 5, "2026-10-B", paid_date="2026-10-30")
    assert [x["paid_date"] for x in c.payouts_for(conn)] == [None, "2026-10-30"]


def test_balance_ignores_fee_like_excel_formula_N_equals_K_minus_L():
    ws = comm_sheet()
    for r in (60, 61):                                    # N = K - L trong file thật
        assert ws.cell(r, 14).value == pytest.approx(ws.cell(r, 11).value - ws.cell(r, 12).value, abs=0.01)
    assert c.final_calc(118961.00, 0.10, 0, 5438.05, fee=30.0)["balance"] == pytest.approx(5982.21, abs=0.01)


IPAY = REAL / "InvoicePayments_1.xlsx"


@pytest.mark.skipif(not IPAY.exists(), reason="thiếu InvoicePayments_1.xlsx")
def test_job_filter_reads_only_job_column_from_real_invoice_payments():
    items = c.read_job_filter(IPAY)
    assert [i["job_no"] for i in items] == ["246107", "268130", "268098"]        # GC246107 - Khan - Brea ...


@pytest.mark.skipif(not IPAY.exists(), reason="thiếu InvoicePayments_1.xlsx")
def test_job_filter_limits_candidates_per_cycle_and_50_formula_unchanged(conn):
    for jn, rec in (("246107", 5000.0), ("268130", 5000.0), ("268098", 5000.0), ("268005", 5000.0)):
        _seed_job(conn, jn, "x", "Jack Yarbrough", rec, contract=10000.0)          # tất cả ~50% hợp đồng
    assert c.filter_jobs(conn, "2026-10-B") is None                                 # chưa có file lọc = không lọc
    res = c.ingest_job_filter(conn, IPAY, "2026-10-B")
    assert res["jobs"] == 3 and res["not_in_jobsites"] == 0
    f = c.filter_jobs(conn, "2026-10-B")
    assert f == {"246107", "268130", "268098"} and c.filter_jobs(conn, "2026-10-A") is None
    rows = c.job_overview(conn, only_jobs=f)
    assert sorted(r["job_no"] for r in rows) == ["246107", "268098", "268130"]
    assert all(r["state"] == "READY_50" and r["suggested"] == 500.0 for r in rows)  # 10000 x 10% x 50%, công thức 50% giữ nguyên
    assert len(c.job_overview(conn)) == 4                                           # không truyền filter thì thấy cả 4
    assert Path(c.snapshots_list(conn)[0]["filename"]).name == "InvoicePayments_1.xlsx" and c.snapshots_list(conn)[0]["kind"] == "job_filter"
    assert c.latest_cycle(conn) == "2026-10-B"


def test_job_filter_needs_job_column(tmp_path):
    wb = openpyxl.Workbook(); wb.active.append(["Client", "Amount"]); wb.active.append(["a", 1])
    f = tmp_path / "x.xlsx"; wb.save(f)
    with pytest.raises(ValueError, match="job column"):
        c.read_job_filter(f)


def test_revert_payout_keeps_audit_and_allows_rerecord(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    c.record_payout(conn, "235001", c.PREPAID, 276.19, "2026-10-A", paid_date="2026-10-14")
    pid = c.payouts_for(conn)[0]["id"]
    r = c.revert_payout(conn, pid, "chốt nhầm số tiền")
    assert r["amount"] == 276.19 and c.payouts_for(conn) == []
    rv = c.reverted_list(conn)[0]
    assert rv["reason"] == "chốt nhầm số tiền" and rv["orig_id"] == pid and rv["paid_date"] == "2026-10-14" and rv["reverted_at"]
    assert {x["job_no"]: x for x in c.job_overview(conn)}["235001"]["prepaid_amount"] is None     # quay lại chờ
    c.record_payout(conn, "235001", c.PREPAID, 300.0, "2026-10-B")                                  # ghi lại số đúng
    assert [p["amount"] for p in c.payouts_for(conn)] == [300.0]
    assert "chốt nhầm" in (conn.data_dir / "payout_reverted.csv").read_text(encoding="utf-8-sig")
    with pytest.raises(ValueError):
        c.revert_payout(conn, pid)                                                                  # đã revert rồi


def test_cannot_revert_prepaid_while_final_exists(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    c.record_payout(conn, "235001", c.PREPAID, 10.0, "2026-10-A")
    c.record_payout(conn, "235001", c.FINAL, 20.0, "2026-10-B")
    pre, fin = sorted(c.payouts_for(conn), key=lambda p: p["kind"] != c.PREPAID)
    with pytest.raises(ValueError, match="Revert the Final first"):
        c.revert_payout(conn, pre["id"])
    c.revert_payout(conn, fin["id"]); c.revert_payout(conn, pre["id"])                              # đúng thứ tự thì được
    assert c.payouts_for(conn) == [] and len(c.reverted_list(conn)) == 2


def test_old_history_file_gets_reverted_table(tmp_path):
    import sqlite3
    d = tmp_path / "old"; d.mkdir()
    h = sqlite3.connect(d / "payout_history.db")
    h.executescript("CREATE TABLE payouts(id INTEGER PRIMARY KEY AUTOINCREMENT, job_no TEXT NOT NULL, kind TEXT NOT NULL,"
                    "amount REAL NOT NULL, cycle TEXT NOT NULL, salesperson TEXT, note TEXT, detail TEXT, created_at TEXT NOT NULL, paid_date TEXT);"
                    "INSERT INTO payouts(job_no,kind,amount,cycle,created_at) VALUES('1','PREPAID_50',10,'2026-10-A','2026-10-01T00:00:00');")
    h.close()
    conn = c.connect(d)
    c.revert_payout(conn, c.payouts_for(conn)[0]["id"], "test")
    assert c.payouts_for(conn) == [] and len(c.reverted_list(conn)) == 1


@pytest.mark.skipif(not IPAY.exists(), reason="thiếu InvoicePayments_1.xlsx")
def test_delete_job_filter_removes_only_the_filter(conn):
    _seed_job(conn, "246107", "x", "Jack Yarbrough", 5000.0, contract=10000.0)
    c.record_payout(conn, "246107", c.PREPAID, 500.0, "2026-10-A")
    sid = c.ingest_job_filter(conn, IPAY, "2026-10-B")["snapshot_id"]
    assert c.job_filters_list(conn)[0]["jobs"] == 3 and c.filter_jobs(conn, "2026-10-B")
    assert c.delete_job_filter(conn, sid) == 3
    assert c.filter_jobs(conn, "2026-10-B") is None and c.job_filters_list(conn) == []     # kỳ không còn file lọc = xem tất cả
    assert [p["amount"] for p in c.payouts_for(conn)] == [500.0]                              # lịch sử đã trả không đổi
    with pytest.raises(ValueError):
        c.delete_job_filter(conn, sid)


def test_search_finds_job_by_change_order_text(conn):
    _seed_job(conn, "246107", "x", "Jack Yarbrough", 5000.0, contract=10000.0)
    conn.execute("INSERT INTO change_orders(snapshot_id,job_no,co_id,title,total_price,status,created_by) VALUES(1,'246107','CO-77','Extra patio',900,'Approved','Bob')")
    conn.commit()
    assert [r["job_no"] for r in c.search_jobs(conn, "patio")] == ["246107"]
    assert c.change_order_detail(conn, "246107", "Jack Yarbrough")[0]["co_id"] == "CO-77"


def test_co_ignore_removes_deduction_and_is_reversible(conn):
    _seed_job(conn, "246107", "x", "Jack Yarbrough", 10000.0, contract=10000.0)
    conn.execute("INSERT INTO change_orders(snapshot_id,job_no,co_id,title,total_price,status,created_by) VALUES(1,'246107','1','x',1000,'Approved','Bob')")
    conn.commit()
    assert c.deducted_change_orders(conn, "246107", "Jack Yarbrough") == 1000.0
    c.set_co_ignore(conn, "246107", "Jack Yarbrough")
    assert c.deducted_change_orders(conn, "246107", "jack  yarbrough") == 0.0                 # không phân biệt hoa thường / khoảng trắng
    assert c.deducted_change_orders(conn, "246107", "Craig Strelecki") == 1000.0              # chỉ cho saler này
    assert c.change_order_detail(conn, "246107", "Jack Yarbrough")[0]["treatment"].startswith("Ignored")
    assert c.co_ignore_list(conn)[0]["job_no"] == "246107"
    c.set_co_ignore(conn, "246107", "Jack Yarbrough", False)
    assert c.deducted_change_orders(conn, "246107", "Jack Yarbrough") == 1000.0


def test_adjustment_subtracts_everything_already_paid(conn):
    """CO đổi sau khi đã trả Final: chỉ trả/thu hồi phần chênh lệch; sau khi ghi điều chỉnh thì hết chênh lệch."""
    _seed_job(conn, "246107", "x", "Jack Yarbrough", 10000.0, contract=10000.0)
    c.record_payout(conn, "246107", c.PREPAID, 500.0, "2026-10-A")
    c.record_payout(conn, "246107", c.FINAL, 9600 * 0.1 - 500, "2026-10-B", detail={"rate": 0.1})
    assert c.adjustments(conn) == []
    conn.execute("INSERT INTO change_orders(snapshot_id,job_no,co_id,title,total_price,status,created_by) VALUES(1,'246107','1','x',1000,'Approved','Bob')")
    conn.commit()
    d = c.adjustments(conn)[0]
    assert round(d["delta"], 2) == -100.0                                                      # (10000-400 thuế-1000 CO)*0.1 - đã trả 960
    c.record_payout(conn, "246107", c.ADJUST, d["delta"], "2026-11-A")
    assert c.adjustments(conn) == []


def test_upload_keeps_no_copy_and_only_latest_numbers(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-B")
    c.ingest_change_orders(conn, CO, "2026-10-B")
    assert not [f for f in (conn.data_dir / "uploads").rglob("*") if f.is_file()]          # không giữ bản sao file
    n_jobs = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    assert conn.execute("SELECT COUNT(*) FROM job_snapshots").fetchone()[0] == n_jobs       # mỗi job chỉ còn 1 dòng số liệu
    assert conn.execute("SELECT COUNT(*) FROM snapshots WHERE kind='jobsites'").fetchone()[0] == 1
    c.record_payout(conn, "235001", c.PREPAID, 100.0, "2026-10-B")
    c.tidy(conn)
    assert [p["amount"] for p in c.payouts_for(conn)] == [100.0]                            # lịch sử trả không đổi
    assert c.job_overview(conn)                                                              # app vẫn đọc được số liệu


def test_tidy_removes_legacy_files(conn):
    legacy = conn.data_dir / "uploads" / "jobsites" / "old.xlsx"
    legacy.write_bytes(b"x" * 10)
    r = c.tidy(conn)
    assert r["files"] == 1 and not legacy.exists()


def test_export_import_history_roundtrip_between_computers(tmp_path, JOBSITES_NEW):
    a = c.connect(tmp_path / "pc_a"); b = c.connect(tmp_path / "pc_b")
    for x in (a, b):
        c.ingest_jobsites(x, JOBSITES_NEW, "2026-10-A")
    c.record_payout(a, "235001", c.PREPAID, 123.45, "2026-10-A", note="manually adjusted", paid_date="2026-10-14")
    c.record_payout(a, "235002", c.PREPAID, 50.0, "2026-10-A")
    c.revert_payout(a, [p for p in c.payouts_for(a) if p["job_no"] == "235002"][0]["id"], "typo")
    c.set_co_ignore(a, "235001", "Brian Tran")
    bundle = json.loads(json.dumps(c.export_bundle(a, {"excluded_jobs": ["1"]})))          # đi qua JSON như file thật
    pv = c.preview_bundle(b, bundle)
    assert pv["new"] == 1 and pv["same"] == 0 and not pv["conflicts"] and pv["co_ignore_new"] == 1
    r = c.import_bundle(b, bundle)
    assert r["added"] == 1 and r["reverted_added"] == 1 and Path(r["backup"]).exists()
    got = c.payouts_for(b)[0]
    assert (got["job_no"], got["amount"], got["paid_date"], got["note"]) == ("235001", 123.45, "2026-10-14", "manually adjusted")
    assert c.co_ignored(b, "235001", "Brian Tran") and len(c.reverted_list(b)) == 1
    again = c.import_bundle(b, bundle)                                                       # nhập lại không nhân đôi
    assert again["added"] == 0 and again["skipped"] == 1 and again["reverted_added"] == 0
    assert len(c.payouts_for(b)) == 1


def test_import_never_overwrites_conflicting_amount(tmp_path, JOBSITES_NEW):
    a = c.connect(tmp_path / "pc_a"); b = c.connect(tmp_path / "pc_b")
    for x in (a, b):
        c.ingest_jobsites(x, JOBSITES_NEW, "2026-10-A")
    c.record_payout(a, "235001", c.PREPAID, 100.0, "2026-10-A")
    c.record_payout(b, "235001", c.PREPAID, 999.0, "2026-10-A")
    bundle = c.export_bundle(a)
    assert len(c.preview_bundle(b, bundle)["conflicts"]) == 1
    assert c.import_bundle(b, bundle)["added"] == 0
    assert c.payouts_for(b)[0]["amount"] == 999.0
    with pytest.raises(ValueError):
        c.preview_bundle(b, {"format": "something else"})


def test_adjustments_skip_final_jobs_without_jobsites_numbers(conn):
    """History imported for jobs that are not in the current Jobsites export must not turn into 'take it all back'."""
    c.record_payout(conn, "246142", c.PREPAID, 100.0, "2026-01-A")
    conn.execute("INSERT INTO hist.payouts(job_no,kind,amount,cycle,salesperson,note,detail,created_at) VALUES('246142','FINAL',500,'2026-01-B','Dean Corbin','', '{\"rate\": 0.1}','2026-01-31T00:00:00')")
    conn.commit()
    assert c.adjustments(conn) == []


def test_import_bundle_replace_deletes_old_history(tmp_path):
    conn = c.connect(tmp_path)
    c.record_payout(conn, "111111", "PREPAID_50", 100.0, "2026-01-A", "old", {}, paid_date=None)
    b = {"format": "commission-history/1", "exported_at": "x", "payouts": [
        {"job_no": "222222", "kind": "PREPAID_50", "amount": 5.0, "cycle": "2026-02-A", "salesperson": "A", "note": "", "detail": "{}",
         "created_at": "2026-02-15T00:00:00", "paid_date": None}], "reverted": [], "co_ignore": [], "settings": {}}
    r = c.import_bundle(conn, b, replace=True)
    assert r["removed"] == 1 and r["added"] == 1
    assert [x[0] for x in conn.execute("SELECT job_no FROM hist.payouts")] == ["222222"]


def test_sync_sources_reads_by_path_and_rereads_on_change(tmp_path, JOBSITES_NEW):
    import shutil, os
    conn = c.connect(tmp_path / "d")
    js = tmp_path / "Jobsites.xlsx"; shutil.copy(JOBSITES_NEW, js)
    S = {"paths": {"js": str(js)}, "sigs": {}}
    r = c.sync_sources(conn, S)
    assert "js" in r["loaded"] and not r["errors"]
    S["sigs"] = r["sigs"]
    assert c.sync_sources(conn, S)["loaded"] == {}                       # same file: not read again
    os.utime(js, (1, 1))                                                 # file changed on disk -> read again
    assert "js" in c.sync_sources(conn, S)["loaded"]
    S["paths"]["js"] = str(tmp_path / "missing.xlsx")                    # missing file: error, last numbers stay
    r = c.sync_sources(conn, S)
    assert "js" in r["errors"] and conn.execute("SELECT COUNT(*) FROM job_snapshots").fetchone()[0] > 0
    S["paths"]["js"] = ""                                                # path cleared -> numbers gone
    S["sigs"] = {"js": "x"}
    c.sync_sources(conn, S)
    assert conn.execute("SELECT COUNT(*) FROM job_snapshots").fetchone()[0] == 0


def test_unticked_change_order_is_not_deducted_and_survives_export(conn, JOBSITES_NEW):
    conn.execute("INSERT INTO change_orders(job_no,co_id,title,total_price,status,created_by,snapshot_id) VALUES('111111','1','a',100,'Approved','Bob',0)")
    conn.execute("INSERT INTO change_orders(job_no,co_id,title,total_price,status,created_by,snapshot_id) VALUES('111111','2','b',50,'Approved','Bob',0)")
    conn.commit()
    assert c.deducted_change_orders(conn, "111111", "Jack") == 150          # default: everything ticked
    c.set_co_skip(conn, "111111", "2", True)
    assert c.deducted_change_orders(conn, "111111", "Jack") == 100
    d = {x["co_id"]: x for x in c.change_order_detail(conn, "111111", "Jack")}
    assert d["1"]["deduct"] and not d["2"]["deduct"] and d["2"]["treatment"].startswith("Not deducted")
    assert c.export_bundle(conn)["co_skip"] == [{"job_no": "111111", "co_id": "2"}]
    c.set_co_skip(conn, "111111", "2", False)
    assert c.deducted_change_orders(conn, "111111", "Jack") == 150


def test_move_payouts_changes_cycle_and_keeps_trace(conn):
    c.record_payout(conn, "111111", "PREPAID_50", 100.0, "2026-01-A", "x", {})
    c.record_payout(conn, "222222", "PREPAID_50", 50.0, "2026-01-A", "x", {})
    ids = [r["id"] for r in c.payouts_for(conn, "2026-01-A")]
    assert c.move_payouts(conn, ids, "2026-03-B") == 2
    assert {r["cycle"] for r in c.payouts_for(conn)} == {"2026-03-B"} and sum(r["amount"] for r in c.payouts_for(conn)) == 150
    assert conn.execute("SELECT COUNT(*) FROM hist.payouts_moved").fetchone()[0] == 2
    assert c.move_payouts(conn, ids, "2026-03-B") == 0
    import pytest
    with pytest.raises(ValueError): c.move_payouts(conn, ids, "nope")


def test_cycle_export_has_overview_and_one_sheet_per_salesperson(conn):
    import io, openpyxl
    from commission.exporter import build_cycle_workbook
    for jn, sp in (("111111", "Jack Yarbrough"), ("222222", "Dean Corbin")):
        conn.execute("INSERT INTO jobs(job_no,salesperson,job_name) VALUES(?,?,?)", (jn, sp, f"GC{jn} - Test"))
    conn.commit()
    c.record_payout(conn, "111111", "PREPAID_50", 100.0, "2026-03-A", "", {"contract": 2000, "rate": 0.1})
    c.record_payout(conn, "222222", "PREPAID_50", 50.0, "2026-03-A", "", {"contract": 1000, "rate": 0.1})
    c.record_payout(conn, "222222", "FINAL", 40.0, "2026-03-A", "", {"contract": 1000, "final_payment": 1000, "tax": 40, "change_orders": 0,
                                                                     "net": 960, "rate": 0.1, "total_commission": 96, "already_paid": 50})
    wb = openpyxl.load_workbook(io.BytesIO(build_cycle_workbook(conn, "2026-03-A")))
    assert wb.sheetnames == ["Overview", "Dean Corbin", "Jack Yarbrough"]
    ov = wb["Overview"]
    assert ov["A7"].value == "Dean Corbin" and ov["B7"].value == "='Dean Corbin'!E6"
    txt = " ".join(str(x.value) for row in ov.iter_rows() for x in row if x.value)
    assert "Change-order" not in txt and "Actual paid" not in txt        # no CO adjustments in this cycle
    assert "111111" in txt and "222222" in txt                            # every job is listed on the Overview
    assert build_cycle_workbook(conn, "2026-04-A")      # empty cycle still produces a valid file


def _invoice_file(tmp_path, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Job", "Client", "Invoice", "Date paid", "Recorded by", "Payment amount", "Payment method", "Status"])
    for r in rows:
        ws.append(r)
    out = tmp_path / "InvoicePayments.xlsx"
    wb.save(out)
    return out


def test_invoice_pay_cycle_filter(conn, JOBSITES_NEW, tmp_path):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    jn = [r["job_no"] for r in conn.execute("SELECT job_no FROM jobs LIMIT 2")] + ["999999"]
    f = _invoice_file(tmp_path, [
        [f"GC{jn[0]} - A - X", "Cl A", "i1", d.datetime(2026, 10, 15, 7), "QB", 100, "QB", "Paid"],        # cycle A
        [f"GC{jn[1]} - B - Y", "Cl B", "i2", d.datetime(2026, 10, 16, 7), "QB", 200, "QB", "Paid"],        # cycle B
        [f"GC{jn[1]} - B - Y", "Cl B", "i3", d.datetime(2026, 10, 31, 7), "QB", 50, "QB", "Paid"],         # cycle B
        [f"GC{jn[2]} - C - Z", "Cl C", "i4", d.datetime(2026, 10, 20, 7), "QB", 999, "QB", "Voided"],      # void: ignored
    ])
    r = c.ingest_job_filter(conn, f)
    assert r["payments"] == 3
    assert c.invoice_cycles(conn) == ["2026-10-B", "2026-10-A"]
    assert c.invoice_jobs(conn, "2026-10-A") == {jn[0]}
    assert c.invoice_jobs(conn, "2026-10-B") == {jn[1]}
    assert c.invoice_paid_in_cycle(conn, "2026-10-B") == {jn[1]: 250}
    assert c.invoice_jobs(conn, "2026-09-A") == set()
    assert c.invoice_jobs(conn, None) == {jn[0], jn[1]}
    c.sync_sources(conn, {"paths": {}, "sigs": {"jf": "x"}})                                      # removing the file clears the payments too
    assert not c.has_invoice_dates(conn) and c.invoice_jobs(conn, "2026-10-A") is None


def test_sales_report_quarters_and_change_orders(conn, JOBSITES_NEW, tmp_path):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    conn.execute("UPDATE job_snapshots SET status='CLOSED' WHERE job_no IN (SELECT job_no FROM jobs LIMIT 2)")
    jns = [r["job_no"] for r in conn.execute("SELECT job_no FROM job_snapshots WHERE status='CLOSED' ORDER BY job_no")]
    for i, jn in enumerate(jns):
        for k in (1, 2, 3, 4):                                                                      # 4 approved COs: must give 4 columns
            conn.execute("INSERT INTO change_orders(job_no,co_id,title,total_price,status,created_by) VALUES(?,?,?,?,?,?)",
                         (jn, str(k), "t", 100.0 * k, "Approved on 1-1", "x"))
        conn.execute("INSERT INTO change_orders(job_no,co_id,title,total_price,status,created_by) VALUES(?,?,?,?,?,?)",
                     (jn, "9", "t", 5000.0, "Declined on 1-1", "x"))                               # not approved: not counted
    conn.commit()
    f = _invoice_file(tmp_path, [
        [f"GC{jns[0]} - A - X", "Cl A", "i1", d.datetime(2026, 1, 5, 7), "QB", 10, "QB", "Paid"],
        [f"GC{jns[0]} - A - X", "Cl A", "i2", d.datetime(2026, 2, 20, 7), "QB", 20, "QB", "Paid"],
        [f"GC{jns[1]} - B - Y", "Cl B", "i3", d.datetime(2026, 10, 29, 7), "QB", 30, "QB", "Paid"],
    ])
    c.ingest_job_filter(conn, f)
    rows = {x["job_no"]: x for x in c.sales_report_rows(conn)}
    a, b = rows[jns[0]], rows[jns[1]]
    assert a["cos"] == [100.0, 200.0, 300.0, 400.0] and a["quarter"] == "Q1 2026" and a["month"] == "Feb pt2" and a["first_date"] == "2026-01-05"
    assert b["quarter"] == "Q4 2026" and b["month"] == "Oct pt2"
    from commission import exporter
    wb = openpyxl.load_workbook(__import__("io").BytesIO(exporter.build_sales_report(conn)))
    assert wb.sheetnames[:3] == ["Summary", "Guilin Sales", "Finished Job"] and "Q4 2026 Sales Filing" in wb.sheetnames and "Q1 2026 Sales Filing" in wb.sheetnames
    ws = wb["Q1 2026 Sales Filing"]
    assert [ws.cell(3, k).value for k in range(6, 10)] == ["#1", "#2", "#3", "#4"]                  # every approved CO has its own column
    assert [ws.cell(4, k).value for k in range(6, 10)] == [100.0, 200.0, 300.0, 400.0]
    only = openpyxl.load_workbook(__import__("io").BytesIO(exporter.build_sales_report(conn, 2026)))
    assert "Q1 2026 Sales Filing" in only.sheetnames


def test_history_sync_with_shared_folder(tmp_path):
    shared = tmp_path / "box"
    shared.mkdir()
    A, B = c.connect(tmp_path / "A"), c.connect(tmp_path / "B")
    sa = {**c.SETTINGS_DEFAULT, "box_hist_dir": str(shared), "hist_sync": {}}
    sb = {**c.SETTINGS_DEFAULT, "box_hist_dir": str(shared), "hist_sync": {}}

    def run(conn, s):
        r = c.sync_history(conn, s)
        s["hist_sync"] = r["state"]
        return r

    assert run(A, sa)["action"] == "push" and (shared / c.HIST_FILE).exists()          # first computer creates the file (empty history)
    c.record_payout(A, "111111", c.PREPAID, 100.0, "2026-10-A", "n")
    assert run(A, sa)["action"] == "push"                                              # a change -> written
    assert run(A, sa)["action"] == "none"                                              # nothing changed -> nothing written
    assert run(B, sb)["action"] == "pull"                                              # the other computer takes it
    assert B.execute("SELECT amount FROM hist.payouts WHERE job_no='111111'").fetchone()[0] == 100.0
    pid = B.execute("SELECT id FROM hist.payouts").fetchone()[0]
    c.revert_payout(B, pid, "mistake")                                                 # revert on B ...
    assert run(B, sb)["action"] == "push"
    assert run(A, sa)["action"] == "pull"                                              # ... reaches A
    assert A.execute("SELECT COUNT(*) FROM hist.payouts").fetchone()[0] == 0
    assert A.execute("SELECT COUNT(*) FROM hist.payouts_reverted").fetchone()[0] == 1
    c.record_payout(A, "222222", c.PREPAID, 50.0, "2026-10-B", "")                       # both change before syncing -> merge, nothing lost
    c.record_payout(B, "333333", c.PREPAID, 70.0, "2026-10-B", "")
    assert run(A, sa)["action"] == "push"
    assert run(B, sb)["action"] == "merge"
    assert run(A, sa)["action"] == "pull"
    for cn in (A, B):
        assert {r[0] for r in cn.execute("SELECT job_no FROM hist.payouts")} == {"222222", "333333"}
    missing = {**sa, "box_hist_dir": str(tmp_path / "nope")}
    assert c.sync_history(A, missing)["status"] == "error"                             # Box Drive not available -> reported, nothing breaks


def test_box_data_folder_picks_files_by_name(tmp_path):
    for n in ("Jobsites.xlsx", "ChangeOrders.xlsx", "Invoices.xlsx", "~$Jobsites.xlsx", "Other.xlsx"):
        (tmp_path / n).write_bytes(b"x")
    got = c.folder_sources(tmp_path)
    assert {k: Path(v).name for k, v in got.items()} == {"js": "Jobsites.xlsx", "co": "ChangeOrders.xlsx", "jf": "Invoices.xlsx"}
    assert c.find_box_folders(extra_roots=[tmp_path])["data"] == str(tmp_path)


def test_manual_overrides_change_state_and_make_a_note(conn, JOBSITES_NEW):
    c.ingest_jobsites(conn, JOBSITES_NEW, "2026-10-A")
    base = {r["job_no"]: r for r in c.job_overview(conn)}
    jn = next(k for k, r in base.items() if r["contract"] and r["received_file"])
    r0 = base[jn]
    ov = {jn: {"contract": {"v": r0["contract"] * 2, "orig": r0["contract"]}}}
    r1 = {r["job_no"]: r for r in c.job_overview(conn, overrides=ov)}[jn]
    assert r1["contract"] == r0["contract"] * 2 and r1["received"] == r0["received_file"] and r1["pct"] == pytest.approx(r0["pct"] / 2)
    assert r1["contract_file"] == r0["contract"] and r1["manual"] == ov[jn]
    assert "Manual edit: Contract Price" in c.manual_note(ov[jn]) and "->" in c.manual_note(ov[jn])
    assert c.manual_note({}) == ""


def test_settings_in_box_folder_and_unavailable_gate(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    data, box = tmp_path / "data", tmp_path / "Box" / "Settings"
    box.mkdir(parents=True)
    s = c.load_settings(data)
    s.update(salespersons=["Jack"], excluded_jobs=["111111"], paths={"js": "C:/x/Jobsites.xlsx"})
    c.save_settings(data, s)                                                            # local mode: one local file
    assert c.enable_box_settings(data, str(box), "my_settings") == "created"
    shared = json.loads((box / "my_settings.json").read_text())
    assert shared["salespersons"] == ["Jack"] and "paths" not in shared                 # shared file: everything except this computer's own keys
    local = json.loads((data / "settings.json").read_text())
    assert set(local) <= set(c.LOCAL_KEYS) and local["paths"]["js"].endswith("Jobsites.xlsx")
    s = c.load_settings(data)
    s["tol"] = 0.05
    c.save_settings(data, s)                                                            # a change goes to the Box file
    assert json.loads((box / "my_settings.json").read_text())["tol"] == 0.05
    (box / "my_settings.json").write_text(json.dumps({**shared, "salespersons": ["Dean"]}))   # changed from another computer -> read at the next start
    assert c.load_settings(data)["salespersons"] == ["Dean"]
    (box / "my_settings.json").rename(box / "gone.json")                                # not signed in / file missing -> nothing is shown
    with pytest.raises(c.BoxUnavailable):
        c.load_settings(data)
    (box / "gone.json").rename(box / "my_settings.json")
    assert c.box_problems({"box_data_dir": str(tmp_path / "nope")}) and not c.box_problems({"box_data_dir": str(box)})
    assert c.enable_box_settings(data, str(box), "my_settings.json") == "loaded"       # same file again: read, not overwritten
    c.disable_box_settings(data)
    assert c.box_settings_file() is None and c.load_settings(data)["salespersons"] == ["Dean"]


def test_job_notes_shared_file(tmp_path):
    S0 = {**c.SETTINGS_DEFAULT}
    assert c.load_notes(tmp_path / "d", S0) == {}
    c.set_note(tmp_path / "d", S0, "111111", "call the customer")                          # local file until a Box folder is chosen
    box = tmp_path / "box"
    box.mkdir()
    r = c.enable_notes_folder(tmp_path / "d", S0, str(box), "notes")
    S1 = {**S0, "box_notes_dir": r["box_notes_dir"], "notes_file": r["notes_file"]}
    assert (box / "notes.json").exists() and c.load_notes(tmp_path / "d", S1)["111111"]["note"] == "call the customer"
    other = json.loads((box / "notes.json").read_text())                                    # another computer writes a note for another job
    other["222222"] = {"note": "x", "updated_at": "2026-01-01T00:00:00", "log": []}
    (box / "notes.json").write_text(json.dumps(other))
    c.set_note(tmp_path / "d", S1, "111111", "paid in cash")                                # our write keeps the other job's note
    n = c.load_notes(tmp_path / "d", S1)
    assert n["222222"]["note"] == "x" and n["111111"]["note"] == "paid in cash" and len(n["111111"]["log"]) == 2
    c.set_note(tmp_path / "d", S1, "111111", "")
    assert c.load_notes(tmp_path / "d", S1)["111111"]["note"] == "" and len(c.load_notes(tmp_path / "d", S1)["111111"]["log"]) == 3
    assert c.box_problems({**S1, "box_notes_dir": str(tmp_path / "nope")})
