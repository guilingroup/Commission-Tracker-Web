"""Logic thuần của bảng Final (không phụ thuộc Streamlit) để test được."""
from . import core as c

FIN_MAP = {"Final Payment": "final_payment", "Sales Tax": "tax", "Change Orders": "change_orders",
           "Net Contract": "net", "Rate": "rate", "Total Commission": "total_commission",
           "Paid Portion": "already_paid", "Card/Loan fee": "fee", "Balance": "balance"}


def apply_edits(df, edited_rows: dict):
    """edited_rows có dạng của st.data_editor: {vị_trí_dòng: {tên_cột: giá_trị}}.
    Mỗi ô sửa → áp công thức Excel cho các cột liên quan (core.cascade_final)."""
    for i, cols in edited_rows.items():
        i = int(i)
        for col, val in cols.items():
            df.at[i, col] = val
            if col in FIN_MAP:
                v = c.cascade_final({k: df.at[i, cc] for cc, k in FIN_MAP.items()}, FIN_MAP[col])
                for cc, k in FIN_MAP.items():
                    df.at[i, cc] = v[k]
    return df


EARLY_MIN = 0.40      # a job found by Search may be added by hand when it is above 40% paid


def pay_list_block(row: dict, mode: str) -> str | None:
    """Why a job found by Search cannot be added by hand to the 50% (mode=PREPAID) or Final (mode=FINAL) table; None = it can.
    By hand, any job above EARLY_MIN can be added to either table; a payment already made is never repeated."""
    if row["excluded"]:
        return "the job is excluded (restore it in the Excluded jobs tab first)"
    if row["state"] == "FINAL_PAID":
        return "Final is already paid"
    if row["state"] == "NO_INVOICE":
        return "the job has no Contract Price"
    if mode == c.PREPAID and row["prepaid_amount"] is not None:
        return "50% is already paid"
    return None if row["pct"] is not None and row["pct"] > EARLY_MIN else "the job is not above 40% paid"


def early_reason(row: dict, mode: str, final_min: float = 0.995, tol: float = 0.02) -> str:
    """Text when a payment is made before the normal level ('' when the job has reached it)."""
    need = final_min if mode == c.FINAL else 0.5 - tol
    return "" if row["pct"] >= need - 1e-9 else f"Added early at {row['pct']:.1%} paid"


def cycle_reason(job: str, chosen: str, paid_by_cycle: dict) -> str:
    """Why the invoice filter hides a job. paid_by_cycle: {cycle: {job_no: amount}}, newest cycle first; chosen may be "ALL"."""
    found = [f"{c.cycle_label(cy)} ({paid[job]:,.2f})" for cy, paid in paid_by_cycle.items() if job in paid]
    where = "found in pay cycle " + "; ".join(found) if found else "no invoice payment date found in any pay cycle"
    return (f"not in the current pay cycle, {where}" if chosen != "ALL" else f"not in the invoice filter, {where}")
