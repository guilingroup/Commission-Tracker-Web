"""The 'Other transactions' sheet of the pay-cycle export (made-up jobs and amounts)."""
import io

import openpyxl

from commission import core as c
from commission.exporter import build_cycle_workbook


def test_other_cycles_are_listed_by_cycle_not_by_paid_date(tmp_path):
    conn = c.connect(tmp_path / "data")
    c.record_payout(conn, "900001", c.PREPAID, 50, "2026-09-B", paid_date="2026-12-20")   # paid late, older cycle
    c.record_payout(conn, "900002", c.PREPAID, 60, "2026-11-A", paid_date="2026-11-20")
    c.record_payout(conn, "900001", c.FINAL, 40, "2026-12-A")                             # the exported cycle
    wb = openpyxl.load_workbook(io.BytesIO(build_cycle_workbook(conn, "2026-12-A")))
    assert wb.sheetnames[0] == "Overview" and wb.sheetnames[-1] == "Other transactions"
    rows = [r for r in wb["Other transactions"].iter_rows(min_row=5, values_only=True) if r[2]]
    assert [(r[0], r[2], r[4], r[6]) for r in rows] == [(c.cycle_label("2026-11-A"), "900002", "50% prepaid", 60),
                                                       (c.cycle_label("2026-09-B"), "900001", "50% prepaid", 50)]
