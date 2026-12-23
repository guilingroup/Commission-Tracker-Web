"""'Total to pay per salesperson' export: the file and its copy on Box (made-up names and amounts)."""
import io

import openpyxl

from commission import boxapi
from commission.exporter import build_totals_workbook

COLS = ["Salesperson", "Jobs", "Prepaid 50%", "Final", "CO adjustment", "Total to pay"]


def test_workbook_has_the_table():
    wb = openpyxl.load_workbook(io.BytesIO(build_totals_workbook("2026-12-A", COLS, [["Ann", 1, 50, 0, 0, 50], ["All", 1, 50, 0, 0, 50]])))
    assert [list(r) for r in wb.active.iter_rows(min_row=4, values_only=True)] == [COLS, ["Ann", 1, 50, 0, 0, 50], ["All", 1, 50, 0, 0, 50]]


def test_same_name_becomes_a_new_version(monkeypatch):
    items, calls = [], []
    monkeypatch.setattr(boxapi, "list_folder", lambda fid: items)

    def fake_upload(folder, path, file_id=None, etag=None):
        calls.append((folder, path.name, file_id, path.read_bytes()))
        if not file_id:
            items.append({"type": "file", "id": "7", "name": path.name})

    monkeypatch.setattr(boxapi, "upload", fake_upload)
    assert boxapi.save_export(boxapi.TOTALS_URL, "Total_to_pay_x.xlsx", b"1") == "created"
    assert boxapi.save_export(boxapi.TOTALS_URL, "Total_to_pay_x.xlsx", b"2") == "replaced"
    assert calls == [("450455624760", "Total_to_pay_x.xlsx", None, b"1"), ("450455624760", "Total_to_pay_x.xlsx", "7", b"2")]
