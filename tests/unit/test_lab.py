from itertools import combinations

import pytest

from webpilot.lab.intent import EXPECTED, Intent, parse_goal, prepare_request
from webpilot.lab.scenarios import SCENARIOS
from webpilot.lab.verify import evaluate_lab, mentions
from webpilot.lab.world import asset, make_world, render_page
from webpilot.models import RunRequest


def test_scenarios_and_independent_specs_match_their_public_goals():
    assert set(SCENARIOS) == set(EXPECTED)
    for key, scenario in SCENARIOS.items():
        inferred = prepare_request(RunRequest(goal=scenario.goal))
        explicit = prepare_request(RunRequest(scenario=key))
        assert inferred == explicit and inferred.scenario == key
        assert parse_goal(scenario.goal) == EXPECTED[key]
    with pytest.raises(ValueError, match="未知"):
        prepare_request(RunRequest(scenario="unknown"))
    with pytest.raises(ValueError, match="不一致"):
        prepare_request(RunRequest(goal="别的任务", scenario="color"))


@pytest.mark.parametrize(
    "text",
    [
        "把这份记录删除",
        "把 10 件晨光露营灯加入购物袋",
        "不要加入购物袋中的晨光露营灯",
        "把云岫轻量帐篷加入购物袋",
        "支付",
        "去其他站点查天气",
        "把第2件青湖水壶加入购物袋",
        "把 -1 件青湖水壶加入购物袋",
        "将1至3件青湖水壶加购",
        "把两件蓝色或绿色的云岫轻量帐篷加入购物袋",
        "先查 QY-1042，再把青湖水壶加入购物袋",
        "周日预约山野观星四位",
        "周五或周日预约山野观星两人",
        "比较云杉日行包和砾石徒步包的净重，再把轻的加入购物车",
        "把最便宜的背包加入购物袋，再使用优惠码",
        "把最便宜的背包加入购物袋，价格在200元以上",
    ],
)
def test_unsupported_goals_are_not_given_an_inferred_oracle(text):
    assert parse_goal(text) is None


def test_goal_variants_without_a_scenario_id():
    assert parse_goal("请把三件青湖水壶加购，打开购物车") == Intent(
        kind="bag", products=("青湖水壶",), quantity=3
    )
    assert parse_goal("请帮忙看看 qy-2208") == Intent(kind="order", order="QY-2208")
    assert parse_goal("报名周日山野观星，三位") == Intent(
        kind="booking", quantity=3, first="周日 19:00"
    )
    assert parse_goal("预算1,000元以内，找价格最低的背包加购") == Intent(
        kind="cheapest", limit=1000
    )
    assert parse_goal("找 390 元以下价格最低的背包，加入购物车") == Intent(
        kind="cheapest", limit=390
    )


def test_world_generation_is_seeded_and_comparisons_are_unambiguous():
    worlds = [make_world(i) for i in range(60)]
    for i, world in enumerate(worlds):
        assert world == make_world(i)
        assert len({p.price for p in world.products}) == len(world.products)
        for left, right in combinations(world.products, 2):
            assert left.weight != right.weight
        assert {
            p.name
            for p in world.products
            if p.stock >= 2 and p.category == "背包" and p.price <= 500
        }
        assert world.product("岩脊登山杖").price * 2 >= world.minimum
        assert len(world.order("QY-1042").pickup) == 6
    assert len({w.coupon for w in worlds}) > 5
    assert len({tuple(w.product("云岫轻量帐篷").swatches) for w in worlds}) > 10
    assert {w.dialog for w in worlds} == {True, False}
    world = make_world(1)
    world.coupon = "</script><p>测试</p>"
    html = render_page(world)
    assert b"</script><p>" not in html and b"__WORLD_DATA__" not in html
    with pytest.raises(ValueError):
        asset("../world.py")


def test_order_needs_matching_page_and_full_answer():
    world = make_world(42)
    order = world.order("QY-1042")
    answer = f"{order.state}，预计 {order.date}，取件码 {order.pickup}"
    visible = f"{order.number} {answer}"

    def check(text=visible, reply=answer, path="/orders"):
        return evaluate_lab(EXPECTED["tracking"], world, reply, text, path, {}, set())

    assert check().passed
    assert not check(path="/").passed
    assert not check(text=answer).passed
    assert not check(reply=f"QY-2208 {answer}").passed
    assert not check(reply=f"取件码 99999，{answer}").passed
    assert not check(reply=f"{answer}7").passed
    assert not check(reply=order.pickup).passed
    assert not check(text="订单加载中").passed


def test_booking_requires_the_initial_failure_and_success_receipt():
    world = make_world(42)
    state = {"booking": {"id": "stars", "slot": "周日 19:00", "qty": 2}}

    def check(reply="周日 19:00，2 人", receipt="模拟预约成功"):
        return evaluate_lab(
            EXPECTED["booking"], world, reply, receipt, "/events/stars", state, set()
        )

    assert not check().passed
    state["soldOut"] = True
    assert check().passed
    assert not check(receipt="已提交").passed
    assert not check(reply="周日 19:00，12 人").passed
    for value in ["-2", "0.2", "1 人、2"]:
        assert not check(reply=f"周日 19:00，{value} 人").passed
    state["booking"]["qty"] = 1
    assert not check().passed


def test_stated_total_cannot_replace_cart_state():
    world = make_world(42)
    item = world.product("云岫轻量帐篷")
    bag = [{"sku": item.sku, "qty": 1, "color": "橙色"}]
    text = f"{item.name} 商品小计 ¥{item.price}"
    answer = f"橙色，小计 ¥{item.price}"

    def check(state, visible=text, reply=answer):
        return evaluate_lab(EXPECTED["color"], world, reply, visible, "/bag", state, set())

    assert check({"bag": bag}).passed
    assert not check({}).passed
    assert not check({"bag": bag}, visible=text + "1").passed
    assert not check({"bag": bag}, reply="蓝色，小计 899").passed
    assert not check({"bag": bag}, reply="橙色，单价899，小计 1099").passed
    assert not check({"bag": bag}, reply="橙色，小计 899，小计 1099").passed
    assert not check({"bag": bag + bag}).passed
    for key, value in [("qty", 2), ("color", "蓝色"), ("sku", "pine")]:
        assert not check({"bag": [{**bag[0], key: value}]}).passed


def test_discount_needs_page_visit_applied_code_and_final_amount():
    world = make_world(7)
    item = world.product("岩脊登山杖")
    subtotal = item.price * 2
    total = subtotal - world.reduction
    state = {"bag": [{"sku": item.sku, "qty": 2, "color": ""}], "coupon": world.coupon}
    text = f"{item.name} 商品小计 ¥{subtotal} 应付金额 ¥{total}"
    answer = f"减免 ￥{world.reduction}，应付 ￥{total}"

    def check(visited, reply=answer):
        return evaluate_lab(EXPECTED["coupon"], world, reply, text, "/bag", state, visited)

    assert check({"/guide"}).passed
    assert check({"/guide"}, f"优惠 -¥{world.reduction}，应付金额为 {total}.00 元").passed
    assert not check({"/guide"}, f"减免{total} 元，应付 {world.reduction} 元").passed
    assert not check({"/guide"}, f"{answer}。最终应付 ¥{total + 1}").passed
    assert not check(set()).passed
    assert not check({"/guide"}, f"减免 {world.reduction} 应付 {subtotal}").passed
    state["coupon"] = "NOT-APPLIED"
    assert not check({"/guide"}).passed


def test_comparison_requires_both_visits_and_correct_direction():
    world = make_world(13)
    light, heavy = sorted(
        [world.product(name) for name in EXPECTED["compare"].products], key=lambda item: item.weight
    )
    gap = heavy.weight - light.weight
    visited = {"/product/" + item.sku for item in (light, heavy)}

    def check(answer, paths=visited):
        return evaluate_lab(EXPECTED["compare"], world, answer, "", "/", {}, paths)

    answer = f"{light.name} 更轻，相差 {gap} 克"
    assert check(answer).passed
    assert not check(answer, {"/product/" + light.sku}).passed
    assert not check(f"{heavy.name}和{light.name}中，{heavy.name}更轻，相差{gap}克").passed
    assert not check(f"{light.name}更轻，相差{gap + 1}克").passed
    assert not mentions("1,180 元", 180) and mentions("1,180 元", 1180)
