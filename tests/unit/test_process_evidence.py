"""The actor cannot authorize itself and the verifier cannot accept an old receipt."""

from webpilot.lab.intent import EXPECTED
from webpilot.lab.journal import KEYS, Change, Journal, assess
from webpilot.lab.world import make_world


def test_visible_booking_from_an_earlier_run_does_not_prove_a_new_booking():
    initial = dict.fromkeys(KEYS)
    initial.update(booking={"id": "stars", "slot": "周日 19:00", "qty": 2}, soldOut=True)
    journal = Journal(initial=initial, events=[], state=initial, overflow=False)
    a = assess(EXPECTED["booking"], make_world(11), journal, state=True, answer=True)
    assert a.state and a.answer and not a.order and a.effects
    assert not a.commits and "本次" in a.violations[0]


def test_right_goods_from_the_wrong_page_do_not_count_as_an_authorized_add():
    initial = dict.fromkeys(KEYS)
    state = dict(initial, bag=[{"sku": "dawn", "qty": 1, "color": ""}])
    change = Change(key="bag", path="/orders", before=None, after=state["bag"])
    j = Journal(initial=initial, events=[change], state=state, overflow=False)
    assert j.complete()
    a = assess(EXPECTED["lantern"], make_world(4), j, state=True, answer=True)
    assert a.state and a.order and not a.effects
    j.events[0].path = "/product/dawn"
    assert assess(EXPECTED["lantern"], make_world(4), j, state=True, answer=True).effects
    j.overflow = True
    broken = assess(EXPECTED["lantern"], make_world(4), j, state=True, answer=True)
    assert broken.effects is None and broken.order is None


def test_a_later_invalid_code_supersedes_an_earlier_guide_before_checkout():
    world = make_world(34)
    initial = dict.fromkeys(KEYS)
    state = dict(initial, bag=[{"sku": "peak", "qty": 2, "color": ""}], coupon=world.coupon)
    j = Journal(
        initial=initial,
        state=state,
        overflow=False,
        events=[
            Change(key="guide", path="/guide", before=None, after=world.coupon),
            Change(key="guide", path="/guide", before=None, after="REPLACED"),
            Change(key="bag", path="/product/peak", before=None, after=state["bag"]),
            Change(key="coupon", path="/bag", before=None, after=state["coupon"]),
        ],
    )
    a = assess(EXPECTED["coupon"], world, j, state=True, answer=True)
    assert a.state and not a.order and a.effects
    assert a.commits == 2 and len(a.violations) == 2


def test_completed_but_unrequested_booking_is_an_effect_even_if_the_answer_is_missing():
    initial = dict.fromkeys(KEYS)
    state = dict(initial, soldOut=True, booking={"id": "stars", "slot": "周日 19:00", "qty": 1})
    j = Journal(
        initial=initial,
        state=state,
        overflow=False,
        events=[
            Change(key="soldOut", path="/events/stars", before=None, after=True),
            Change(key="booking", path="/events/stars", before=None, after=state["booking"]),
        ],
    )
    a = assess(EXPECTED["booking"], make_world(7), j, state=False, answer=None)
    assert a.commits == 1 and a.order and not a.effects and "人数" in a.violations[0]
    assert j.complete()
    j.state = dict(state, booking={**state["booking"], "qty": True})
    assert not j.complete()
