"""Check the words left after reading fields in the lab's limited command language.

A recognized item and an action verb alone are insufficient. Unknown modifiers may
be material (delivery, membership, a delay, etc.). A false negative is preferable
to authorizing a write while silently throwing away part of an instruction.
"""

from __future__ import annotations

import re

_COMMON = """
请 麻烦 帮忙 帮我 请帮忙 给我 给 把 将 在 到 先 首先 然后 接着 再 最后 并 并且 且 之后 后
了 的 和 与 及 以及 并在 我 想要 需要 我要 完成 之后 打开 进入 返回 前往 查看 检查 核对 确认
告诉我 返回给我 回答 显示 给出 报告 告知 说明 写出 说出 实际 最终 一下 就 好 谢谢
"""
_CART = """
加入 加购 加到 加入到 放入 放进 放到 添加到 添加 装入 购物袋 购物车
选购 挑选 找到 找 搜索 搜 选择 选 选中 商品 名称 商品名 商品名称 商品详情 详情页
有货 现货 筛选 最便宜 价格最低 最低价 最实惠 背包 中 里 一款 那款 从 款 所选 颜色 款式
橙色 蓝色 绿色 紫色
数量 件数 总共 共计 一共 共 总计 合计 小计 价格 价钱 单价 总价 金额 总额 总金额
只在 时 才 就 如果 若 则 只要
"""
_COUPON = """
指南 会员指南 到会员指南 查到 查 查找 找到 获取 记下 记录 并用 再用 使用 应用 兑换 抵扣 用券
用 该 此 会员 优惠码 折扣码 满减码 码 会员减免 减免 应付 优惠 折后
"""
_BOOK = """
预约 报名 参加 山野观星 观星 活动 名额 人数 模拟 成功 场次 场 时间
首选 优先 只选 选 选择 选中 周六 周日 周天 星期六 星期日 星期天
若满员 如满员 若满 如满 如果满员 若已满 如果已满 如已满 满员 已满 没有票 没有名额 没有位置 没票 没名额 没位置
改 改成 改到 改为 改约 则 就 备选 候选 其次 不行就
"""


def _lexicon(words: str) -> re.Pattern[str]:
    alternatives = sorted(set(words.split()), key=lambda s: (-len(s), s))
    return re.compile(r"""[\s,，。.!、:;'"「」『』“”《》()]+|""" + "|".join(alternatives))


_BOOKING = _lexicon(_COMMON + _BOOK)
_GOODS = _lexicon(_COMMON + _CART)
_WITH_CODE = _lexicon(_COMMON + _CART + _COUPON)


def covered(rest: str, *, booking: bool = False, coupon: bool = False) -> bool:
    """Consume from the current position only. No skipping unrecognized clauses."""
    tokens = _BOOKING if booking else _WITH_CODE if coupon else _GOODS
    start = 0
    while start < len(rest):
        word = tokens.match(rest, start)
        if not word:
            return False
        start = word.end()
    return True
