"""Exercise public goal grammar, prices and guide data without consulting a hidden catalogue."""

import pytest

from webpilot.config import LAB_ORIGIN
from webpilot.lab.intent import parse_goal
from webpilot.lab.writes import ConfirmedLine, Voucher, WriteGuard, displayed_price
from webpilot.models import Action, Element, Observation


@pytest.mark.parametrize(
    "goal",
    [
        "先不加购青湖水壶，只看价格",
        "怎么把青湖水壶加入购物袋",
        "青湖水壶能加购吗？",
        "试算将两件青湖水壶加入购物车的价格",
        "把青湖水壶加入购物袋，等我确认",
        "勿把晨光露营灯添加到购物袋",
        "别报名周日山野观星",
        "查询周日有没有山野观星的预约",
        "先把青湖水壶加入购物袋，然后再加购一件",
        "将两到三件青湖水壶加购",
        "看青湖水壶在购物袋的价格",
        "青湖水壶加购一件，顺便查下优惠码",
        "将一件青湖水壶加购，单价在100至130元",
        "只在不超过一百元时加购青湖水壶",
        "把单价低于120.01元的青湖水壶加购",
        "加购青湖水壶，预算100美元",
        "青湖水壶单价100元以上才加购",
        "青湖水壶加购，总价上限100元，单价60元以内",
    ],
)
def test_negative_ambiguous_and_unsupported_goals_never_authorize_a_write(goal):
    assert parse_goal(goal) is None
    guard = WriteGuard(goal)
    assert not guard.want


@pytest.mark.parametrize(
    ("constraint", "can_add"),
    [
        ("单价不高于129元", True),
        ("单价低于129元", False),
        ("单价不超过128元", False),
        ("总价不超过258元", True),
        ("合计在257元以内", False),
        ("总预算≤257元", False),
        ("每件最多129块钱", True),
        ("每件少于130元", True),
        ("总价小于258元", False),
        ("合计258元以内", True),
        ("单价上限为129元", True),
        ("预算1,000元以内", True),
    ],
)
def test_price_limits_do_not_confuse_unit_price_with_subtotal(constraint, can_add):
    want = parse_goal(f"将两件青湖水壶加购，{constraint}")
    assert want and want.within_budget(129) == can_add


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("¥219\n卡片 ¥219", 219),
        ("¥219\n¥399", None),
        ("¥219.19", None),
        ("¥2,199", None),
        ("¥999999999", None),
        ("未展示", None),
    ],
)
def test_ax_repeated_price_and_conflicting_or_inexact_prices(value, expected):
    assert (
        displayed_price(Observation(url="https://example.test", title="商品", ax=value)) == expected
    )


def test_a_voucher_must_not_mix_with_products_that_were_already_in_the_cart():
    guard = WriteGuard("先查会员指南优惠码，将两件岩脊登山杖加购，再使用该码")
    guard.voucher = Voucher("HIKE118", 400, 60)
    add = Element(id=3, role="button", name="加入购物袋")
    obs = Observation(
        url=LAB_ORIGIN + "/product/peak",
        title="岩脊登山杖 · 栖野户外",
        text="岩脊登山杖 ¥219",
        elements=[
            Element(id=1, role="link", name="购物袋 1"),
            Element(id=2, role="combobox", name="数量", value="2"),
            add,
        ],
    )
    guard.observe(obs)
    result = guard.prepare(obs, add, Action(tool="click", target=3), visual=False)
    assert result.code == "precondition" and "已有商品" in result.detail


def test_voucher_binds_to_specific_color_terms_and_current_item_total():
    line = ConfirmedLine("云岫轻量帐篷", "橙色", 899, 2)
    text = (
        "云岫轻量帐篷\n橙色 · 单价 ¥899\n移除\n数量\n¥1798\n"
        "商品小计 ¥1798\n会员减免 −¥60\n应付金额 ¥1738"
    )
    obs = Observation(
        url=LAB_ORIGIN + "/bag",
        title="购物袋",
        text=text,
        elements=[
            Element(id=1, role="link", name="购物袋 2"),
            Element(id=2, role="combobox", name="数量", value="2"),
        ],
    )
    assert line.matches(obs, 60) and not line.matches(obs, 0)
    for change in (
        text.replace("橙色", "蓝色"),
        text.replace("899", "899.50"),
        text.replace("1798", "1790").replace("1738", "1730"),
        text + "\n另一项 · 单价 ¥0",
        text + "\n会员减免 −¥60",
    ):
        assert not line.matches(obs.model_copy(update={"text": change}), 60)
    assert not line.matches(obs.model_copy(update={"truncated": True}), 60)


def test_use_the_latest_single_public_voucher_only():
    g = WriteGuard("先查会员指南优惠码，将两件岩脊登山杖加购，再使用该码")

    def obs(code):
        return Observation(
            url=LAB_ORIGIN + "/guide", title="指南", text="满 400 元减 60 元 会员优惠码 " + code
        )

    g.observe(obs("HIKE118"))
    assert g.voucher == Voucher("HIKE118", 400, 60)
    g.observe(obs("HIKE239"))
    assert g.voucher == Voucher("HIKE239", 400, 60)
    g.observe(obs("HIKE239，会员优惠码 HIKE118"))
    assert g.voucher is None
    g.observe(obs("HIKE239 已过期"))
    assert g.voucher is None


def test_reading_a_product_price_does_not_establish_a_cheapest_offer():
    goal = "加购两件500元以内最便宜的背包"
    g = WriteGuard(goal)
    add = Element(id=3, role="button", name="加入购物袋")
    obs = Observation(
        url=LAB_ORIGIN + "/product/pine",
        title="云杉日行包 · 栖野户外",
        text="背包 / 现货 云杉日行包 ¥300",
        elements=[
            Element(id=1, role="link", name="购物袋 0"),
            Element(id=2, role="combobox", name="数量", value="2"),
            add,
        ],
    )
    g.observe(obs)
    check = g.prepare(obs, add, Action(tool="click", target=3), visual=False)
    assert check.code == "precondition" and "最低有货单价" in check.detail


@pytest.mark.parametrize(
    "word",
    [
        "总共",
        "总计",
        "两件共计",
        "加在一起",
        "加起来",
        "合起来",
        "合计金额",
        "预算上限为",
        "总金额",
        "一共",
        "总价",
    ],
)
def test_totals_cannot_be_reinterpreted_as_per_item_caps(word):
    instruction = word + ("" if word.endswith("上限为") else "不超过") + "240元"
    want = parse_goal(f"将两件青湖水壶加购，{instruction}")
    assert want and want.total_limit == 240 and want.limit is None
    assert not want.within_budget(129)


@pytest.mark.parametrize(
    ("goal", "quantity"),
    [
        ("给我加购青湖水壶，数量为3", 3),
        ("加购青湖水壶，数量＝三", 3),
        ("加购青湖水壶 × 2", 2),
        ("加购青湖水壶x4", 4),
        ("加购青湖水壶，数量: 3 件，预算 390 元", 3),
        ("加购３件青湖水壶，单价不超过１３０元", 3),
        ("报名山野观星，周日晚上七点，人数=2", 2),
        ("周日十九时预约三人山野观星", 3),
        ("预约周六山野观星2人，若满员改为周日", 2),
        ("预约周日山野观星19:00 2人", 2),
        ("预约周日19:00人数2的山野观星", 2),
    ],
)
def test_explicit_quantities_never_turn_into_one(goal, quantity):
    want = parse_goal(goal)
    assert want and want.quantity == quantity


@pytest.mark.parametrize(
    "goal",
    [
        "加购青湖水壶3瓶",
        "加购青湖水壶，5",
        "加购青湖水壶，单价正好140元才行",
        "加购青湖水壶，共二百五十",
        "加购青湖水壶，事先问我",
        "加购青湖水壶×9",
        "加购青湖水壶，数量为-1",
        "加购青湖水壶，数量为0.5",
        "加购青湖水壶二十个",
        "加购青湖水壶，数量1或3",
        "加购两件青湖水壶，数量为3",
        "加购两件青湖水壶，最多三件",
        "加购青湖水壶，总共两件，合计200至300元",
        "加购4件青湖水壶，单价200日元以内",
        "加购两件青湖水壶，预算1000港币",
        "加购两件青湖水壶，合计不超过人民币二百五十",
        "加购两件青湖水壶，总预算不少于200元",
        "加入收藏夹后看看青湖水壶的购物袋",
        "不要真的执行，告诉我怎么加购两件青湖水壶",
        "请先征得我的同意再加购青湖水壶",
        "加购蓝色或红色的云岫轻量帐篷",
        "加购两件岩脊登山杖，使用优惠码 WRONG123",
        "加购两件岩脊登山杖，必须用 HIKE100",
        "周日9点帮我预约山野观星",
        "周六 19:00 或周日 20点预约山野观星",
        "周六早上帮我预约山野观星",
        "预约山野观星 周六下午7点半",
        "预约周日山野观星，时间19:300",
        "预约周日山野观星，上午19:00",
        "报名山野观星 周日，人数4",
        "山野观星周日预约2位，周六不行",
        "报名周日山野观星，在我确认后提交",
        "报名周日山野观星，先和我确认",
        "查周日山野观星预约",
        "看看周日山野观星能不能预约",
        "山野观星周日的预约规则",
        "预约周六或周日的山野观星",
        "预约周六和周日的山野观星",
    ],
)
def test_unhandled_constraints_do_not_authorize_defaults(goal):
    assert parse_goal(goal) is None


def test_unchanged_clear_booking_and_guide_still_authorize_exactly_one_goal():
    for phrase in ("晚上七点", "19时", "１９：００", "晚七点"):
        found = parse_goal(f"预约周日{phrase}的山野观星，两位")
        assert found and found.first == "周日 19:00" and found.quantity == 2
    assert parse_goal("到会员指南查优惠码，加购两件岩脊登山杖，使用该码")
