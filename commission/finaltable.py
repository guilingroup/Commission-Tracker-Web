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
