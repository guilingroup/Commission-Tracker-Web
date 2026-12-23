"""Excel export of one pay cycle: an Overview sheet, then one sheet per salesperson.

Everything that can be a formula is a formula (totals, commission, net, balance), so the file recalculates if somebody edits a number.
Change orders are shown as ONE total per job (no change-order detail).
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime

from openpyxl import Workbook
from openpyxl.formatting.rule import FormulaRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import core as c

FONT = "Arial"
NAVY, BLUE_BAND, GREY, AMBER, INPUT = "1F3864", "D9E2F3", "F2F2F2", "FFE699", "FFF2CC"
MONEY = '#,##0.00;[Red](#,##0.00);"-"'
PCT = "0.0%"
DATE = "mm/dd/yyyy"
thin = Side(style="thin", color="BFBFBF")
BOX = Border(left=thin, right=thin, top=thin, bottom=thin)
TOP = Border(top=Side(style="medium", color=NAVY), bottom=Side(style="double", color=NAVY))


def _f(bold=False, size=10, color="000000", italic=False):
    return Font(name=FONT, bold=bold, size=size, color=color, italic=italic)


def _fill(hex_):
    return PatternFill("solid", fgColor=hex_)


def _sheet_name(name: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]\:\*\?\/\\]", " ", name).strip()[:31] or "Sheet"
    n, i = base, 2
    while n.lower() in used or n.lower() == "overview":
        n = f"{base[:28]} {i}"
        i += 1
    used.add(n.lower())
    return n


def _date(v):
    if not v:
        return "—"
    try:
        return datetime.fromisoformat(str(v)[:10]).date()
    except ValueError:
        return "—"


def _full_name(x, jobs_name):
    return str(x.get("job_name") or jobs_name.get(x["job_no"]) or "").strip()


def _code(x, jobs_name):
    """Unique job code with its prefix ('GC654321'); the 6 digits if the Jobsites file has no name for the job."""
    m = re.match(r"^\s*([A-Za-z]{0,4}\d{6})", _full_name(x, jobs_name))
    return m.group(1).upper() if m else x["job_no"]


def _addr(x, jobs_name):
    """Everything after the code in the Jobsites 'Job Name' (the job address)."""
    rest = re.sub(r"^\s*[A-Za-z]{0,4}\d{6}\s*[-–:]?\s*", "", _full_name(x, jobs_name)).strip()
    return rest or "—"


def _header(ws, row, heads, widths_from=1):
    for i, h in enumerate(heads, widths_from):
        cell = ws.cell(row, i, h)
        cell.font, cell.fill, cell.border = _f(True, 10, "FFFFFF"), _fill(NAVY), BOX
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.row_dimensions[row].height = 42


def _band(ws, row, text, ncols):
    for i in range(1, ncols + 1):
        ws.cell(row, i).fill = _fill(BLUE_BAND)
    ws.cell(row, 1, text).font = _f(True, 11, NAVY)
    ws.row_dimensions[row].height = 22


def _page(ws, landscape=True):
    ws.sheet_view.showGridLines = False
    ws.page_setup.orientation = "landscape" if landscape else "portrait"
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.print_options.horizontalCentered = True


def _person_sheet(wb, name, sheet, cycle_label, items, jobs_name):
    ws = wb.create_sheet(sheet)
    _page(ws)
    NC = 12
    pre = sorted((x for x in items if x["kind"] == c.PREPAID), key=lambda x: x["job_no"])
    fin = sorted((x for x in items if x["kind"] == c.FINAL), key=lambda x: x["job_no"])
    adj = sorted((x for x in items if x["kind"] == c.ADJUST), key=lambda x: x["job_no"])
    code = lambda x: _code(x, jobs_name)
    addr = lambda x: _addr(x, jobs_name)

    ws["A1"] = f"{name}  ·  Commission Statement"
    ws["A1"].font = _f(True, 16, NAVY)
    ws["A2"] = cycle_label
    ws["A2"].font = _f(True, 12)

    # ---- summary box (rows 5-9); filled with formulas once the tables below are laid out
    _header(ws, 5, ["Payment type", "", "", "Jobs", "Amount"])
    ws.merge_cells("A5:C5")
    ws.row_dimensions[5].height = 22
    labels = ["New sales: 50% commission prepaid", "Closed jobs: final commission balance"] + (["Change-order adjustments"] if adj else [])
    TR = 6 + len(labels)                       # row of "TOTAL TO PAY"
    for i, t in enumerate(labels):
        r = 6 + i
        ws.cell(r, 1, t).font = _f()
        ws.merge_cells(start_row=r, start_column=1, end_row=r, end_column=3)
        for col in range(1, 6):
            ws.cell(r, col).border = BOX
    ws.cell(TR, 1, "TOTAL TO PAY").font = _f(True, 11)
    ws.merge_cells(start_row=TR, start_column=1, end_row=TR, end_column=3)
    for col in range(1, 6):
        ws.cell(TR, col).border, ws.cell(TR, col).fill = TOP, _fill(GREY)

    r = TR + 2
    T0 = r
    # ---- 1. new sales
    _band(ws, r, "1.  New sales — 50% commission prepaid", NC)
    r += 1
    _header(ws, r, ["Job No.", "Job address", "Contract Amount", "Commission Rate", "Commission Amount (100%)", "50% Commission Paid"])
    r += 1
    p0 = r
    for x in pre:
        d = c.flatten_detail(x)
        ws.cell(r, 1, code(x)); ws.cell(r, 2, addr(x))
        ws.cell(r, 3, d["contract"]); ws.cell(r, 4, d["rate"])
        ws.cell(r, 5, f'=IF(AND(ISNUMBER(C{r}),ISNUMBER(D{r})),C{r}*D{r},"")')
        ws.cell(r, 6, x["amount"])
        r += 1
    if not pre:
        ws.cell(r, 2, "None in this cycle").font = _f(italic=True, color="7F7F7F")
        r += 1
    p1 = r - 1
    ws.cell(r, 1, "Subtotal")
    ws.cell(r, 6, f"=SUM(F{p0}:F{p1})")
    prepaid_total = r
    r += 3

    # ---- 2. closing jobs
    _band(ws, r, "2.  Closed jobs — final commission", NC)
    r += 1
    _header(ws, r, ["Job No.", "Job address", "Contract Amount", "Final Payment", "Sales Tax", "Change Orders (total)", "Net Contract",
                    "Commission Rate", "Total Commission", "Paid Portion (50% already paid)", "Balance (calculated)", "Final Paid this cycle"])
    r += 1
    f0 = r
    for x in fin:
        d = c.flatten_detail(x)
        ws.cell(r, 1, code(x)); ws.cell(r, 2, addr(x))
        ws.cell(r, 3, d["contract"])
        if d["final_payment"] is not None:
            ws.cell(r, 4, d["final_payment"]); ws.cell(r, 5, d["tax"] or 0); ws.cell(r, 6, d["change_orders"] or 0)
            ws.cell(r, 7, f"=D{r}-E{r}-F{r}")
            ws.cell(r, 8, d["rate"])
            ws.cell(r, 9, f"=G{r}*H{r}")
            ws.cell(r, 10, d["already_paid"] or 0)
            ws.cell(r, 11, f"=I{r}-J{r}")
        ws.cell(r, 12, x["amount"])
        r += 1
    if not fin:
        ws.cell(r, 2, "None in this cycle").font = _f(italic=True, color="7F7F7F")
        r += 1
    f1 = r - 1
    ws.cell(r, 1, "Subtotal")
    for col in (4, 5, 6, 7, 9, 10, 11, 12):
        L = get_column_letter(col)
        ws.cell(r, col, f"=SUM({L}{f0}:{L}{f1})")
    final_total = r
    if fin:
        ws.conditional_formatting.add(f"K{f0}:L{f1}", FormulaRule(formula=[f'AND(ISNUMBER($K{f0}),ABS($K{f0}-$L{f0})>0.01)'], fill=_fill(AMBER)))
    r += 3

    # ---- 3. adjustments
    adj_total = None
    if adj:
        _band(ws, r, "3.  Change-order adjustments", NC)
        r += 1
        _header(ws, r, ["Job No.", "Job address", "Note", "", "", "Amount"])
        ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=5)
        r += 1
        a0 = r
        for x in adj:
            ws.cell(r, 1, code(x)); ws.cell(r, 2, addr(x))
            ws.cell(r, 3, x["note"] or "CO adjustment"); ws.merge_cells(start_row=r, start_column=3, end_row=r, end_column=5)
            ws.cell(r, 6, x["amount"])
            r += 1
        ws.cell(r, 1, "Subtotal")
        ws.cell(r, 6, f"=SUM(F{a0}:F{r - 1})")
        adj_total = r
        a_rng = (a0, r - 1)
        r += 2

    # ---- summary formulas
    ws["D6"], ws["E6"] = f"=COUNTA(A{p0}:A{p1})", f"=F{prepaid_total}"
    ws["D7"], ws["E7"] = f"=COUNTA(A{f0}:A{f1})", f"=L{final_total}"
    if adj:
        ws["D8"], ws["E8"] = f"=COUNTA(A{a_rng[0]}:A{a_rng[1]})", f"=F{adj_total}"
    ws.cell(TR, 5, f"=SUM(E6:E{TR - 1})")
    for rr in range(6, TR + 1):
        ws.cell(rr, 4).number_format = "0"
        ws.cell(rr, 5).number_format = MONEY
        ws.cell(rr, 4).alignment = Alignment(horizontal="center")
        for col in (4, 5):
            ws.cell(rr, col).font = _f(rr == TR, 11 if rr == TR else 10)

    # ---- formatting of the tables: (first row, last row, subtotal row, last column, {column: number format})
    blocks = [(p0, p1, prepaid_total, 6, {3: MONEY, 4: PCT, 5: MONEY, 6: MONEY}),
              (f0, f1, final_total, 12, {3: MONEY, 4: MONEY, 5: MONEY, 6: MONEY, 7: MONEY, 8: PCT, 9: MONEY, 10: MONEY, 11: MONEY, 12: MONEY})]
    if adj:
        blocks.append((a_rng[0], a_rng[1], adj_total, 6, {6: MONEY}))
    for first, lastr, sub, lastc, fmts in blocks:
        for rr in range(first, lastr + 1):
            for col in range(1, lastc + 1):
                cell = ws.cell(rr, col)
                cell.border = BOX
                if cell.font.name != FONT or cell.font.color is None or cell.font.color.rgb != "FF7F7F7F":
                    cell.font = _f(italic=cell.font.italic, color=cell.font.color.rgb[2:] if (cell.font.color is not None and isinstance(cell.font.color.rgb, str) and cell.font.color.rgb != "FF000000") else "000000")
                if col in fmts:
                    cell.number_format = fmts[col]
        for col in range(1, lastc + 1):
            cell = ws.cell(sub, col)
            cell.border, cell.fill, cell.font = TOP, _fill(GREY), _f(True)
            if col > 2:
                cell.number_format = MONEY
    for col, w in zip("ABCDEFGHIJKL", (16, 44, 16, 16, 16, 16, 16, 12, 16, 18, 16, 16)):
        ws.column_dimensions[col].width = w
    ws.print_title_rows = "1:2"
    ws.freeze_panes = "A5"
    return ws, bool(adj)


OTHER_SHEET = "Other transactions"


def _other_sheet(wb, rows, cycle_label, jobs_name):
    """Every payment recorded in the OTHER pay cycles, grouped and ordered by pay cycle (newest first), not by paid date."""
    ws = wb.create_sheet(OTHER_SHEET)
    _page(ws)
    NC = 7
    ws["A1"] = "Payments in other pay cycles"
    ws["A1"].font = _f(True, 16, NAVY)
    ws["A2"] = f"Everything in the history except {cycle_label}, newest pay cycle first. Not part of this statement's totals."
    ws["A2"].font = _f(False, 9, "595959", True)
    _header(ws, 4, ["Pay cycle", "Salesperson", "Job No.", "Job address", "Payment type", "Paid date", "Amount"])
    kind_txt = {c.PREPAID: "50% prepaid", c.FINAL: "Final (100%)", c.ADJUST: "Change-order adjustment"}
    order = {c.PREPAID: 0, c.FINAL: 1, c.ADJUST: 2}
    r = 5
    for cy in sorted({x["cycle"] for x in rows}, reverse=True):          # cycle keys 'YYYY-MM-A/B' sort by time
        _band(ws, r, c.cycle_label(cy), NC)
        r += 1
        first = r
        for x in sorted((x for x in rows if x["cycle"] == cy),
                        key=lambda x: ((x["salesperson"] or "").lower(), x["job_no"], order.get(x["kind"], 9))):
            vals = [c.cycle_label(cy), x["salesperson"] or "(no salesperson)", _code(x, jobs_name), _addr(x, jobs_name),
                    kind_txt.get(x["kind"], x["kind"]), _date(x.get("paid_date")), x["amount"]]
            for col, v in enumerate(vals, 1):
                cell = ws.cell(r, col, v)
                cell.font, cell.border = _f(), BOX
            ws.cell(r, 6).number_format, ws.cell(r, 7).number_format = DATE, MONEY
            r += 1
        ws.cell(r, 1, f"Subtotal — {c.cycle_label(cy)}")
        ws.cell(r, 7, f"=SUM(G{first}:G{r - 1})").number_format = MONEY
        for col in range(1, NC + 1):
            ws.cell(r, col).fill, ws.cell(r, col).font, ws.cell(r, col).border = _fill(GREY), _f(True), BOX
        r += 2
    if not rows:
        ws.cell(r, 1, "No payments in other pay cycles").font = _f(italic=True, color="7F7F7F")
    for col, w in zip("ABCDEFG", (28, 22, 14, 44, 24, 14, 16)):
        ws.column_dimensions[col].width = w
    ws.print_title_rows = "4:4"
    ws.freeze_panes = "A5"


def build_totals_workbook(cycle: str, columns: list[str], rows: list[list]) -> bytes:
    """The table 'Total to pay per salesperson in a cycle' as it is on screen. The last row is the total of all salespeople."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Total to pay"
    _page(ws)
    ws["A1"] = "Total to pay per salesperson"
    ws["A1"].font = _f(True, 16, NAVY)
    ws["A2"] = f"Pay cycle: {c.cycle_label(cycle)}"
    ws["A2"].font = _f(True, 12)
    _header(ws, 4, columns)
    for r, vals in enumerate(rows, 5):
        last = r == 4 + len(rows)
        for col, v in enumerate(vals, 1):
            cell = ws.cell(r, col, v)
            cell.font, cell.border = _f(last), TOP if last else BOX
            if last:
                cell.fill = _fill(GREY)
            if col > 2:
                cell.number_format = MONEY
    for i, w in enumerate([28, 8] + [18] * (len(columns) - 2), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_cycle_workbook(conn, cycle: str) -> bytes:
    """Excel file for one pay cycle (all salespeople), as bytes."""
    rows = c.payouts_for(conn, cycle)
    cl = c.cycle_label(cycle)
    jobs_name = {r["job_no"]: r["job_name"] for r in conn.execute("SELECT job_no,job_name FROM jobs")}
    by: dict[str, list] = {}
    for x in rows:
        by.setdefault(re.sub(r"\s+", " ", (x["salesperson"] or "").strip()) or "(no salesperson)", []).append(x)
    wb = Workbook()
    ov = wb.active
    ov.title = "Overview"
    _page(ov)
    used: set[str] = {OTHER_SHEET.lower()}
    sheets = {}
    for name in sorted(by, key=str.lower):
        sheets[name] = _sheet_name(name, used)
    # person sheets first (to know the cells), the Overview then points at them
    for name in sorted(by, key=str.lower):
        _person_sheet(wb, name, sheets[name], cl, by[name], jobs_name)
    has_adj = any(x["kind"] == c.ADJUST for x in rows)

    ov["A1"] = "Commission Statement"
    ov["A1"].font = _f(True, 18, NAVY)
    ov["A2"] = f"Pay cycle: {cl}"
    ov["A2"].font = _f(True, 13)
    ov["A3"] = f"Prepared {date.today():%m/%d/%Y}"
    ov["A3"].font = _f(False, 9, "595959", True)
    names = sorted(by, key=str.lower)
    # ---- A. totals per salesperson (amounts only; click a name to open that tab)
    heads = ["Salesperson", "New sales:\n50% prepaid", "Closed jobs:\nfinal balance"] + (["Change-order\nadjustments"] if has_adj else []) + ["TOTAL TO PAY"]
    NS = len(heads)
    _band(ov, 5, "Total to pay per salesperson", 6)
    _header(ov, 6, heads)
    r0 = r = 7
    for name in names:
        q = f"'{sheets[name]}'"
        ov.cell(r, 1, name).hyperlink = f"#{q}!A1"
        ov.cell(r, 1).font = Font(name=FONT, size=10, bold=True, color="0563C1", underline="single")
        ov.cell(r, 2, f"={q}!E6"); ov.cell(r, 3, f"={q}!E7")
        if has_adj:
            ov.cell(r, 4, f"={q}!E8" if any(x["kind"] == c.ADJUST for x in by[name]) else 0)
        ov.cell(r, NS, f"=SUM(B{r}:{get_column_letter(NS - 1)}{r})")
        for col in range(1, NS + 1):
            ov.cell(r, col).border = BOX
            if col > 1:
                ov.cell(r, col).number_format = MONEY
                ov.cell(r, col).font = _f(col == NS)
        r += 1
    if not by:
        ov.cell(r, 1, "No payments recorded in this cycle").font = _f(italic=True, color="7F7F7F")
        r += 1
    ov.cell(r, 1, "TOTAL")
    for col in range(2, NS + 1):
        L = get_column_letter(col)
        ov.cell(r, col, f"=SUM({L}{r0}:{L}{r - 1})").number_format = MONEY
    for col in range(1, NS + 1):
        ov.cell(r, col).border, ov.cell(r, col).fill, ov.cell(r, col).font = TOP, _fill(GREY), _f(True, 11)
    r += 3

    # ---- B. every job paid in the cycle
    _band(ov, r, "All jobs paid in this cycle", 6)
    r += 1
    _header(ov, r, ["Salesperson", "Job No.", "Job address", "Payment type", "Contract Amount", "Amount paid"])
    r += 1
    kind_txt = {c.PREPAID: "50% prepaid", c.FINAL: "Final", c.ADJUST: "Change-order adjustment"}
    order = {c.PREPAID: 0, c.FINAL: 1, c.ADJUST: 2}
    sub_rows = []
    for name in names:
        g0 = r
        for x in sorted(by[name], key=lambda x: (order.get(x["kind"], 9), x["job_no"])):
            d = c.flatten_detail(x)
            vals = [name, _code(x, jobs_name), _addr(x, jobs_name), kind_txt.get(x["kind"], x["kind"]), d["contract"], x["amount"]]
            for col, v in enumerate(vals, 1):
                cell = ov.cell(r, col, v)
                cell.font, cell.border = _f(), BOX
            ov.cell(r, 5).number_format = ov.cell(r, 6).number_format = MONEY
            r += 1
        ov.cell(r, 1, f"Subtotal — {name}")
        ov.cell(r, 6, f"=SUM(F{g0}:F{r - 1})").number_format = MONEY
        for col in range(1, 7):
            ov.cell(r, col).fill, ov.cell(r, col).font, ov.cell(r, col).border = _fill(GREY), _f(True), BOX
        sub_rows.append(r)
        r += 2
    if by:
        ov.cell(r, 1, "TOTAL")
        ov.cell(r, 6, "=" + "+".join(f"F{x}" for x in sub_rows)).number_format = MONEY
        for col in range(1, 7):
            ov.cell(r, col).border, ov.cell(r, col).fill, ov.cell(r, col).font = TOP, _fill(GREY), _f(True, 11)
        r += 3
    for i, w in enumerate([26, 16, 44, 24, 18, 18], 1):
        ov.column_dimensions[get_column_letter(i)].width = w
    ov.freeze_panes = "A5"
    wb.calculation.fullCalcOnLoad = True
    _other_sheet(wb, [x for x in c.payouts_for(conn) if x["cycle"] != cycle], cl, jobs_name)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ================================================================= sales report (by quarter and year)
def _d(v):
    return datetime.fromisoformat(v).date() if v else None


def _sales_sheet(ws, title, rows, last_head, closing_col, show_total=True):
    """Header like the manual 'Guilin Cabinets Sales Summary': GC #, Closing, Customer, First Payment, Contract, Change Order #1..#n,
    Final Payment, PMT Received, Balance Due, Payment Progress, Credit Card Fee, Designer, <last_head>.
    Every change order of a job has its own column (#1, #2, #3 ... as many as the most any job has, at least 3)."""
    n = max([3] + [len(x["cos"]) for x in rows])
    cE = 5                                              # Contract Amount
    cF, cL = 6, 5 + n                                   # change order columns
    cFin, cPmt, cBal, cPrg, cFee, cDes, cLast = cL + 1, cL + 2, cL + 3, cL + 4, cL + 5, cL + 6, cL + 7
    heads = {1: "GC #", 2: "Closing", 3: "Customer Name", 4: "First Payment\nReceived (Date)", cE: "Contract\nAmount",
             cFin: "Final Payment\nReceived (Date)", cPmt: "PMT Received", cBal: "Balance Due", cPrg: "Payment\nProgress",
             cFee: "Credit Card\nFee", cDes: "Designer", cLast: last_head}
    ws.cell(1, 1, title).font = _f(True, 14)
    ws.cell(1, cFin, "Date:").font = _f(True, 10)
    ws.cell(1, cPmt, date.today()).number_format = DATE
    for col in range(1, cLast + 1):
        a = ws.cell(2, col, heads.get(col))
        a.font, a.fill, a.border = _f(True, 10, "FFFFFF"), _fill(NAVY), BOX
        a.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        b = ws.cell(3, col)
        b.fill, b.border = _fill(NAVY), BOX
    ws.cell(2, cF, "Change Order")
    ws.merge_cells(start_row=2, start_column=cF, end_row=2, end_column=cL)
    for k in range(n):
        h = ws.cell(3, cF + k, f"#{k + 1}")
        h.font, h.alignment = _f(True, 10, "FFFFFF"), Alignment(horizontal="center")
    for col in range(1, cLast + 1):
        if col not in range(cF, cL + 1):
            ws.merge_cells(start_row=2, start_column=col, end_row=3, end_column=col)
    ws.row_dimensions[2].height = 30
    r = 4
    r0 = r
    for x in rows:
        name = "\n".join(t for t in (x["client"], x["rest"]) if t)
        vals = {1: x["code"], 2: x["quarter"] if closing_col else None, 3: name, 4: _d(x["first_date"]), cE: x["contract"],
                cFin: _d(x["final_date"]), cFee: None, cDes: x["designer"]}
        if closing_col:
            vals[cLast] = x["month"]
        for col, v in vals.items():
            if v is not None:
                ws.cell(r, col, v)
        for k, amt in enumerate(x["cos"]):
            ws.cell(r, cF + k, amt)
        items = x["items"]
        if items and abs(sum(items) - x["received"]) < 0.01:
            ws.cell(r, cPmt, "=" + "+".join(f"{round(a, 2):g}" for a in items))      # itemized like the manual report
        else:
            ws.cell(r, cPmt, round(x["received"], 2))
        base = f"E{r}+SUM({get_column_letter(cF)}{r}:{get_column_letter(cL)}{r})"
        ws.cell(r, cBal, f"=ROUND({base}-{get_column_letter(cPmt)}{r},2)")
        ws.cell(r, cPrg, f'=IF(({base})=0,"",{get_column_letter(cPmt)}{r}/({base}))')
        for col in range(1, cLast + 1):
            cell = ws.cell(r, col)
            cell.border = BOX
            cell.font = _f()
            cell.alignment = Alignment(vertical="center", wrap_text=(col == 3), horizontal="center" if col in (1, 2, 4, cFin, cDes, cLast) else None)
        for col in (4, cFin):
            ws.cell(r, col).number_format = DATE
        for col in [cE] + list(range(cF, cL + 1)) + [cPmt, cBal, cFee]:
            ws.cell(r, col).number_format = MONEY
        ws.cell(r, cPrg).number_format = PCT
        ws.row_dimensions[r].height = 15 * max(1, name.count("\n") + 1)
        r += 1
    r1 = r - 1
    tot = None
    if show_total and rows:
        r += 1
        ws.cell(r, 1, "TOTAL")
        ws.cell(r, 3, f'=COUNTA(A{r0}:A{r1})&" jobs"')
        for col in [cE] + list(range(cF, cL + 1)) + [cPmt, cBal]:
            L = get_column_letter(col)
            ws.cell(r, col, f"=SUM({L}{r0}:{L}{r1})").number_format = MONEY
        for col in range(1, cLast + 1):
            ws.cell(r, col).border, ws.cell(r, col).fill, ws.cell(r, col).font = TOP, _fill(GREY), _f(True, 10)
        tot = r
    widths = {1: 11, 2: 11, 3: 36, 4: 14, cE: 14, cFin: 14, cPmt: 15, cBal: 15, cPrg: 11, cFee: 11, cDes: 18, cLast: 14}
    for col in range(1, cLast + 1):
        ws.column_dimensions[get_column_letter(col)].width = widths.get(col, 12)
    ws.freeze_panes = "D4"
    if rows:
        ws.auto_filter.ref = f"A3:{get_column_letter(cLast)}{r1}"
    ws.sheet_view.zoomScale = 90
    return {"tot": tot, "E": get_column_letter(cE), "co": (get_column_letter(cF), get_column_letter(cL)),
            "pmt": get_column_letter(cPmt), "bal": get_column_letter(cBal)}


def build_sales_report(conn, year: int | None = None, final_min: float = 0.995) -> bytes:
    """Sales report workbook: Summary (per year and quarter), Guilin Sales (jobs not closed), Finished Job (closed jobs),
    then one sheet per closing quarter ('Q4 2026 Sales Filing', newest first). The closing quarter and month come from the date of the last
    invoice payment (Date paid). A year can be chosen; None = every year."""
    rows = c.sales_report_rows(conn, final_min)
    openj = [x for x in rows if not x["closed"]]
    done = [x for x in rows if x["closed"] and (year is None or (x["final_date"] or "")[:4] == str(year))]
    wb = Workbook()
    summ = wb.active
    summ.title = "Summary"
    g = wb.create_sheet("Guilin Sales")
    _sales_sheet(g, "GUILIN CABINETS SALES SUMMARY", openj, "Notes", closing_col=False, show_total=False)
    fj = wb.create_sheet("Finished Job")
    done_sorted = sorted(done, key=lambda x: (x["final_date"] or "", x["job_no"]), reverse=True)
    _sales_sheet(fj, "GUILIN CABINETS SALES SUMMARY — FINISHED JOBS" + (f" {year}" if year else ""), done_sorted, "Closing Month", closing_col=True)
    by_q: dict[str, list] = {}
    for x in done:
        if x["quarter"]:
            by_q.setdefault(x["quarter"], []).append(x)
    order = sorted(by_q, key=lambda q: (q[3:], q[:2]), reverse=True)
    info = {}
    for q in order:
        ws = wb.create_sheet(f"{q} Sales Filing")
        info[q] = (ws.title, _sales_sheet(ws, f"{q} — SALES FILING", sorted(by_q[q], key=lambda x: (x["final_date"], x["job_no"])),
                                          "Closing Month", closing_col=True))
    # ---- summary
    summ.cell(1, 1, "SALES REPORT — CLOSED JOBS BY QUARTER" + (f" ({year})" if year else "")).font = _f(True, 14)
    summ.cell(2, 1, f"Prepared {date.today():%m/%d/%Y}. Closing quarter = date of the last invoice payment (Date paid).").font = _f(False, 9, "595959", True)
    _header(summ, 4, ["Closing quarter", "Jobs closed", "Contract Amount", "Change orders", "PMT Received", "Balance Due"])
    r = 5
    r0 = r
    for q in order:
        title, m = info[q]
        t, q_ = m["tot"], f"'{title}'"
        co_a, co_b = m["co"]
        summ.cell(r, 1, q).hyperlink = f"#{q_}!A1"
        summ.cell(r, 1).font = Font(name=FONT, size=10, bold=True, color="0563C1", underline="single")
        summ.cell(r, 2, len(by_q[q]))
        summ.cell(r, 3, f"={q_}!{m['E']}{t}")
        summ.cell(r, 4, f"=SUM({q_}!{co_a}{t}:{co_b}{t})")
        summ.cell(r, 5, f"={q_}!{m['pmt']}{t}")
        summ.cell(r, 6, f"={q_}!{m['bal']}{t}")
        for col in range(1, 7):
            summ.cell(r, col).border = BOX
            if col > 1:
                summ.cell(r, col).font = _f()
                summ.cell(r, col).number_format = "0" if col == 2 else MONEY
        r += 1
    if not order:
        summ.cell(r, 1, "No closed job has an invoice payment date in this selection.").font = _f(italic=True, color="7F7F7F")
        r += 1
    else:
        summ.cell(r, 1, "TOTAL")
        for col in range(2, 7):
            L = get_column_letter(col)
            summ.cell(r, col, f"=SUM({L}{r0}:{L}{r - 1})").number_format = "0" if col == 2 else MONEY
        for col in range(1, 7):
            summ.cell(r, col).border, summ.cell(r, col).fill, summ.cell(r, col).font = TOP, _fill(GREY), _f(True, 10)
    nodate = [x for x in done if not x["quarter"]]
    if nodate:
        summ.cell(r + 2, 1, f"{len(nodate)} closed jobs have no invoice payment date (not in the invoice file); they are listed in 'Finished Job' with an empty Closing column.").font = _f(False, 9, "595959", True)
    for col, w in zip("ABCDEF", (22, 13, 18, 16, 18, 18)):
        summ.column_dimensions[col].width = w
    wb.calculation.fullCalcOnLoad = True
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
