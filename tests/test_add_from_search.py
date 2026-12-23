"""Which jobs found by Search may be added by hand to the 50% / Final tables (made-up rows)."""
from commission import core as c
from commission.finaltable import early_reason, pay_list_block


def row(state, pct, prepaid=None, excluded=False):
    return {"state": state, "pct": pct, "prepaid_amount": prepaid, "excluded": excluded}


def allowed(r):
    return pay_list_block(r, c.PREPAID) is None, pay_list_block(r, c.FINAL) is None


def test_above_40_percent_can_be_added():
    assert allowed(row("WAITING", 0.40)) == (False, False)
    assert allowed(row("WAITING", 0.41)) == (True, True)
    assert allowed(row("READY_50", 0.50)) == (True, True)
    assert allowed(row("PREPAID", 0.70, prepaid=50)) == (False, True)
    assert allowed(row("READY_FINAL", 1.0)) == (True, True)


def test_never_paid_twice_or_without_data():
    assert allowed(row("FINAL_PAID", 1.0, prepaid=50)) == (False, False)
    assert allowed(row("NO_INVOICE", None)) == (False, False)
    assert allowed(row("READY_FINAL", 1.0, excluded=True)) == (False, False)


def test_early_note():
    assert early_reason(row("WAITING", 0.45), c.PREPAID) == "Added early at 45.0% paid"
    assert early_reason(row("READY_50", 0.48), c.PREPAID) == ""
    assert early_reason(row("MISSED_50", 0.70), c.FINAL) == "Added early at 70.0% paid"
    assert early_reason(row("READY_FINAL", 1.0), c.FINAL) == ""
