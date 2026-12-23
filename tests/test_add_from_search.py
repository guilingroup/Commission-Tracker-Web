"""Which jobs found by Search may be added by hand to the 50% / Final tables (made-up rows)."""
from commission import core as c
from commission.finaltable import pay_list_block


def row(state, prepaid=None, excluded=False):
    return {"state": state, "prepaid_amount": prepaid, "excluded": excluded}


def allowed(r):
    return pay_list_block(r, c.PREPAID) is None, pay_list_block(r, c.FINAL) is None


def test_payment_rules_still_apply():
    assert allowed(row("WAITING")) == (False, False)
    assert allowed(row("READY_50")) == (True, False)
    assert allowed(row("MISSED_50")) == (True, False)
    assert allowed(row("PREPAID", prepaid=50)) == (False, False)
    assert allowed(row("READY_FINAL")) == (True, True)
    assert allowed(row("READY_FINAL", prepaid=50)) == (False, True)
    assert allowed(row("FINAL_PAID", prepaid=50)) == (False, False)
    assert allowed(row("NO_INVOICE")) == (False, False)
    assert allowed(row("READY_FINAL", excluded=True)) == (False, False)
