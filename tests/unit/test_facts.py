"""Conflict, expiry, isolation and retention under distractor pressure."""

import pytest

from webpilot.agent.context import make_context
from webpilot.agent.memory import TraceMemory
from webpilot.models import Action, Decision, Element, Observation, Outcome

GOAL = "按会员指南最新的优惠码用券"
SITE = "https://shop.webpilot.test"


def page(text="", path="/guide", title="会员指南", *, site=SITE, channels=None):
    return Observation(
        title=title,
        url=site + path,
        text=text,
        channels=channels or ["dom", "ax"],
    )


def remember(memory, obs, note=""):
    memory.remember(
        obs,
        Decision(action=Action(tool="wait"), intent="观察页面", note=note),
        Outcome(ok=True, detail="已观察"),
    )


def context(memory, obs=None):
    return make_context(GOAL, obs or page("", "/bag", "购物袋"), memory, 6200, 12)


def test_bare_quote_and_label_expire_before_next_decision():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("会员优惠码 HIKE186"), "HIKE186")
    assert all(item.step == 1 and item.field == "coupon" for item in memory.facts.records)
    updated = page("会员优惠码 HIKE223")
    assert "HIKE186" not in context(memory, updated)
    assert "HIKE223" in context(memory, updated)
    assert "HIKE186" in memory.facts  # Projecting a turn does not change memory.
    remember(memory, updated, "HIKE223")
    assert "HIKE186" not in context(memory)
    assert "已查到并保存优惠码 HIKE223" in context(memory)
    assert memory.facts.superseded == 2
    assert all(f.step == 2 for f in memory.facts.records)


def test_separate_campaigns_require_disambiguation():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("会员优惠码 HIKE186"))
    remember(memory, page("折扣码 WALK388", "/hiking", "徒步专场"))
    text = context(memory)
    assert all(item in text for item in ("HIKE186", "WALK388", "先核实来源"))
    assert "无需再查" not in text
    assert memory.facts.coupon(page()).conflict


def test_multiple_codes_on_one_page_are_not_compacted_into_a_guess():
    memory = TraceMemory()
    remember(memory, page("优惠码 HIKE186，折扣码 WALK388"))
    assert "先核实来源" in context(memory)


@pytest.mark.parametrize("warning", ["优惠码无效", "会员优惠码已经过期", "优惠码 HIKE186 已过期"])
def test_expired_coupon_must_not_be_recommended(warning):
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("优惠码 HIKE186"), "HIKE186")
    remember(memory, page(warning))
    text = context(memory)
    assert "HIKE186" not in text
    assert "已失效" in text
    remember(memory, page("优惠码 NEW2026"))
    assert "已查到并保存优惠码 NEW2026" in context(memory)


def test_rejection_in_a_different_form_expires_only_the_rejected_value():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("会员优惠码 HIKE186"))
    remember(memory, page("优惠码 WALK388", "/walk", "徒步专场"))
    bag = page("优惠码无效，请查看会员指南", "/bag", "购物袋")
    bag.elements = [Element(id=1, name="优惠码", value="HIKE186", role="textbox")]
    remember(memory, bag, note="HIKE186")
    assert "HIKE186" not in context(memory)
    assert "WALK388" in context(memory)


def test_quoted_coupon_not_suggested_to_another_origin():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("优惠码 HIKE186"), "HIKE186")
    other = page(site="https://another.invalid")
    assert "HIKE186" not in context(memory, other)
    assert not memory.facts.coupon(other).value
    assert "HIKE186" in context(memory)


def test_relevant_fact_survives_capacity_and_text_budget():
    memory = TraceMemory(goal=GOAL, max_facts=5)
    remember(memory, page("会员优惠码 HIKE186"), "HIKE186")
    for n in range(24):
        remember(memory, page(f"净重 {n} 克", f"/p/{n}", f"商品 {n}"))
    assert len(memory.facts) == 5
    assert "HIKE186" in make_context(GOAL, page("", "/bag"), memory, 1000, 3)
    memory.facts.clear()
    assert "HIKE186" not in context(memory)


def test_measurements_replaced_by_source_and_entity():
    goal = "对比风雨衣和天幕净重相差几克"
    memory = TraceMemory(goal=goal, max_facts=4)
    remember(memory, page("净重 580 克", "/a", "风雨衣"))
    remember(memory, page("净重 810 克", "/b", "天幕"))
    updated = page("净重 600 克", "/a", "风雨衣")
    text = make_context(goal, updated, memory, 6200, 3)
    assert "相差 210 克" in text and "580" not in text
    remember(memory, updated)
    assert all("580" not in rec.text for rec in memory.facts.records)
    remember(memory, page("净重 999 克", "/c", "风雨衣"))
    text = make_context(goal, page(), memory, 6200, 3)
    assert "有冲突" in text and "计算结果" not in text


def test_visual_only_cannot_lookup_or_replace_hidden_facts():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("优惠码 HIKE186"))
    obs = page("优惠码 HIKE223", channels=["vision"])
    assert "HIKE" not in context(memory, obs)
    assert not memory.facts.coupon(obs).value
    remember(memory, obs)
    assert "HIKE186" in context(memory) and "HIKE223" not in context(memory)


def test_same_coupon_with_updated_threshold_replaces_terms_and_invalidates_notes():
    memory = TraceMemory(goal=GOAL)
    previous = "满 200 元减 20 元，会员优惠码 HIKE112"
    current = "满 400 元减 40 元，会员优惠码 HIKE112"
    remember(memory, page(previous), previous)
    assert memory.facts.coupon(page("", "/bag")).terms == (200, 20)
    assert previous not in context(memory, page(current))
    assert memory.facts.coupon(page(current)).terms == (400, 40)
    remember(memory, page(current))
    assert previous not in context(memory)
    remember(memory, page(previous, "/summer", "夏季活动"))
    assert memory.facts.coupon(page()).conflict


def test_expiration_from_one_site_does_not_poison_another():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("会员优惠码 HIKE112 已失效"))
    assert memory.facts.coupon(page()).expired
    other = "https://catalog.test"
    assert not memory.facts.coupon(page(site=other)).expired
    remember(memory, page("会员优惠码 FRESH2026", site=other))
    assert memory.facts.coupon(page()).expired
    assert memory.facts.coupon(page(site=other)).value == "FRESH2026"


def test_only_a_unique_current_coupon_input_can_show_fill_progress():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("会员优惠码 HIKE223"))
    bag = page("", "/bag", "购物袋")
    field = Element(id=8, role="textbox", name="优惠码")
    bag.elements = [field, Element(id=2, role="textbox", name="其他", value="HIKE223")]
    assert "已查到并保存优惠码" in context(memory, bag)
    assert "已填入最新" not in context(memory, bag)
    field.value = "HIKE186"
    assert "已有值与最新优惠码不同" in context(memory, bag)
    field.value = "HIKE223"
    assert "当前输入框已填入最新优惠码" in context(memory, bag)
    field.disabled = True
    assert "已填入最新" not in context(memory, bag)
    field.disabled = False
    field.sensitive = True
    assert "无法唯一核实" in context(memory, bag)
    field.sensitive = False
    bag.elements.append(field.model_copy(update={"id": 9}))
    assert "无法唯一核实" in context(memory, bag)
    assert "已填入最新" not in context(memory, bag)


def test_superseded_value_is_not_suggested_by_the_old_fill_action_or_plan():
    memory = TraceMemory(goal=GOAL)
    remember(memory, page("满 400 元减 40 元，会员优惠码 HIKE186"), "HIKE186")
    bag = page("", "/bag", "购物袋")
    bag.elements.append(Element(id=1, role="textbox", name="优惠码"))
    memory.remember(
        bag,
        Decision(
            plan=["填写HIKE186", "再核实"],
            action=Action(tool="fill", target=1, value="HIKE186"),
            intent="输入优惠码",
        ),
        Outcome(ok=True, detail="填入 HIKE186"),
        replan="再核对一下hike186",
    )
    assert "HIKE186" in context(memory)
    updated = page("会员优惠码 HIKE223")
    assert "hike186" not in context(memory, updated).casefold()
    remember(memory, updated)
    latest = context(memory)
    assert "hike186" not in latest.casefold() and "HIKE223" in latest
    assert "旧码已隐藏" in latest
    assert "HIKE186" in memory.recent[1].action
    assert "输入框 [1] 当前为空" in context(memory, bag)
    assert "最新优惠码是 HIKE223" in context(memory, bag)
    assert not memory.facts.sources(bag, latest[:12])
    refs = memory.facts.sources(bag, latest)
    assert len(refs) == 1 and refs[0].step == 3 and refs[0].quote == "优惠码 HIKE223"


def test_lower_case_expiry_and_offer_closure_invalidate_the_displayed_value():
    for withdrawal in ("优惠码 hike186 已过期", "本次优惠已结束"):
        memory = TraceMemory(goal=GOAL)
        remember(memory, page("优惠码 HIKE186"))
        remember(memory, page(withdrawal))
        assert "HIKE186" not in context(memory)
        assert "已失效" in context(memory)


def test_spacing_inside_a_quote_cannot_make_it_outlive_the_original_fact():
    memory = TraceMemory(goal="比较雨衣和天幕净重")
    remember(memory, page("雨衣净重 580 克", "/a", "雨衣"), "净重580克")
    assert "净重580克" in context(memory)
    remember(memory, page("雨衣净重 620 克", "/a", "雨衣"))
    assert "580" not in context(memory)
    assert not memory.facts.sources(page(channels=["vision"]), context(memory))
