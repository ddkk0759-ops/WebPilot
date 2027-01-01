"""Public task cards. The planner is only given the goal, never a scenario ID."""

from webpilot.models import Schema


class Scenario(Schema):
    id: str
    title: str
    goal: str
    focus: str
    level: int


_SCENARIOS = [
    Scenario(
        id="backpack",
        title="筛选背包",
        goal="在 500 元以内的有货背包中，选最便宜的一款，把 2 件加入购物袋。打开购物袋，回答商品名称和小计。",
        focus="筛选与计算",
        level=2,
    ),
    Scenario(
        id="color",
        title="按颜色选帐篷",
        goal="打开「云岫轻量帐篷」，选择橙色款，将 1 件加入购物袋。打开购物袋，回答所选颜色和小计。",
        focus="视觉定位",
        level=2,
    ),
    Scenario(
        id="tracking",
        title="查询物流",
        goal="查询订单 QY-1042 的物流，回答物流状态、预计送达日期和取件码。",
        focus="动态加载",
        level=1,
    ),
    Scenario(
        id="coupon",
        title="跨页使用优惠",
        goal="先在会员指南查到优惠码，再将 2 件「岩脊登山杖」加入购物袋。在购物袋使用该码，回答减免金额和应付金额。",
        focus="多标签页与记忆",
        level=3,
    ),
    Scenario(
        id="booking",
        title="预约观星活动",
        goal="预约 2 个「山野观星」名额，首选周六 19:00，若满员则改周日 19:00。确认模拟预约成功后，回答场次和人数。",
        focus="异常恢复与重规划",
        level=3,
    ),
    Scenario(
        id="compare",
        title="比较背包净重",
        goal="分别打开「云杉日行包」和「砾石徒步包」的商品详情，比较净重。回答更轻的商品名称和相差的克数。",
        focus="跨页面信息归纳",
        level=2,
    ),
    Scenario(
        id="lantern",
        title="添加露营灯",
        goal="把 1 件「晨光露营灯」加入购物袋，打开购物袋并回答商品名称和小计。",
        focus="基本操作",
        level=1,
    ),
    Scenario(
        id="blue",
        title="识别蓝色色样",
        goal="打开「云岫轻量帐篷」，选择蓝色款，将 2 件加入购物袋。打开购物袋，回答所选颜色和小计。",
        focus="视觉定位",
        level=2,
    ),
]
SCENARIOS = {s.id: s for s in _SCENARIOS}
