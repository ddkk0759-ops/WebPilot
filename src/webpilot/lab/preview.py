"""Preview the simulated store's interpretation, without opening a website or planning."""

from __future__ import annotations

import re
import unicodedata

from pydantic import Field

from webpilot.lab.delivery import LABELS
from webpilot.lab.intent import COLOR, Intent, mentions_order, parse_goal, permission_issue
from webpilot.models import Schema, WriteOperation


class PreviewRequest(Schema):
    goal: str = Field(min_length=1, max_length=1200)


class DraftOption(Schema):
    label: str
    goal: str = Field(min_length=1, max_length=1200)


class Clarification(Schema):
    question: str
    options: tuple[DraftOption, DraftOption]


class Preview(Schema):
    title: str
    intent: Intent | None
    operations: list[WriteOperation]
    fields: dict[str, str]
    note: str
    estimate: DraftOption | None = Field(default=None, exclude_if=lambda value: value is None)
    clarification: Clarification | None = Field(
        default=None, exclude_if=lambda value: value is None
    )


def _estimate(goal: str, want: Intent | None) -> DraftOption | None:
    """Suggest only a single-product read. Re-parse to rule out losing a constraint."""
    if want is None:
        text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", goal))
        price = r"(?:价格|价钱|单价|小计|合计|总价)"
        # Only a complete read-first pattern can offer a draft. Never carry the
        # “then buy” part across or infer a purchase from a request for a price.
        item = (
            re.fullmatch(rf"(?:我想知道)?加购(.{{2,30}})的{price}[。?]?", text)
            or re.fullmatch(rf"(?:请)?先告诉我{price},(?:然后|再)加购(.{{2,30}})[。!]?", text)
            or re.fullmatch(rf"(?:请)?加购(.{{2,30}}),先告诉我{price}[。!]?", text)
        )
        if not item:
            return None
        candidate = parse_goal("只查价:" + item[1])
        if not candidate or candidate.kind != "quote":
            return None
    elif want.kind == "bag" and not want.color:
        candidate = want.model_copy(update={"kind": "quote"})
    else:
        return None
    draft = f"只查价：{candidate.quantity} 件{candidate.products[0]}"
    if candidate.total_limit is not None:
        draft += f"，合计不超过 {candidate.total_limit} 元"
    elif candidate.limit is not None:
        draft += f"，单价不超过 {candidate.limit} 元"
    if parse_goal(draft) != candidate:
        return None
    return DraftOption(label="改成只查价", goal=draft)


_BARE_CAP = re.compile(
    r"[，,。;；]\s*(?P<cap>(?:不超过|不高于|最多|至多|低于|少于|小于)\s*[0-9０-９]{1,7}\s*元"
    r"|[0-9０-９]{1,7}\s*元\s*(?:以内|以下|封顶))\s*[。.!！]?$"
)


def _budget_question(goal: str) -> Clarification | None:
    """Offer only an insertion. Both readings must independently pass the full grammar."""
    match = _BARE_CAP.search(goal)
    if not match or len(goal) + 2 > 1200:
        return None
    i = match.start("cap")
    total_text = goal[:i] + "合计" + goal[i:]
    unit_text = goal[:i] + "单价" + goal[i:]
    total, unit = parse_goal(total_text), parse_goal(unit_text)
    if not total or not unit or total.kind not in {"bag", "cheapest"} or total.quantity < 2:
        return None
    price = total.total_limit
    if (
        price is None
        or total.limit is not None
        or unit != total.model_copy(update={"limit": price, "total_limit": None})
    ):
        return None
    qty = total.quantity
    return Clarification(
        question=f"价格限制按 {qty} 件合计，还是按每件计算？",
        options=(
            DraftOption(label=f"{qty} 件合计最多 {price} 元", goal=total_text),
            DraftOption(
                label=f"每件最多 {price} 元，{qty} 件合计最多 {qty * price} 元", goal=unit_text
            ),
        ),
    )


def _guidance(goal: str) -> str:
    """Describe relevant limits without guessing a replacement instruction."""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", goal))
    if re.search(r"授权|同意|答复|许可|等我|待我|先.{0,4}确认|征得|确认后再", text):
        return (
            "指令中的二次确认条件会保留，本次不会提交。"
            "希望逐笔核对时，可另写明确指令并在工作台勾选“提交前让我确认”。"
        )
    if issue := permission_issue(text):
        return issue
    if re.search(r"询问|想知道|说明|解释|教程|能否|能不能|是否|[?吗么]|怎么|如何|看看|只查", text):
        return "提问和查看操作说明不代表允许提交。可在示例里查看支持的任务。"
    if re.search(r"观星|报名|预约", text):
        if re.search(r"件数|[\d一二两三四五六七八九十](?:件|支|顶|把|只|盏|份)", text):
            return "预约需要明确人数，请用“人”或“位”表示，限 1 到 3 人。"
        return "观星只支持周六或周日 19:00，限 1 到 3 人。要改期时需另写首选满员后的备选场次。"
    if "背包" in text and COLOR.search(text):
        return "当前商城没有可核对的背包颜色。不会忽略颜色条件选购其他背包。"
    if re.search(r"人数|[\d一二两三四五六七八九十](?:个人|人(?!民币)|位|名)", text):
        return "人数不能用来推断商品件数。请写明要加购几件。"
    if re.search(r"元|预算|单价|总价|总额|金额|上限|[≤<¥]", text):
        return "支持一个整元上限，请明确写出“单价不超过”或“总预算不超过”。"
    if re.search(r"半件|几件|瓶|双|箱|套|对|数量|件数|[×*]|[0-9]件", text):
        return "每次只加购一种商品，数量用 1 至 8 的整数和“件”表示。无法确定数量时不会默认加一件。"
    if re.search(r"价|便宜|以内|以下|优惠|满减|包邮", text):
        return (
            "支持一个整元上限，请区分“单价不超过”和“总预算不超过”。运费、会员价等额外条件无法核对。"
        )
    if "帐篷" in text:
        return "请选择一种颜色。商城支持橙色、蓝色、绿色或紫色。"
    return "请写明一个目标、数量和必要条件。可以从示例开始修改。切换到模型策略也不会放宽写入限制。"


def preview_goal(query: PreviewRequest) -> Preview:
    # The same public grammar as WriteGuard. No lookup of seeds or inventory.
    want = parse_goal(query.goal)
    fields: dict[str, str] = {}
    operations: list[WriteOperation] = []
    if want is None:
        if mentions_order(query.goal):
            return Preview(
                title="不会发起订单查询",
                intent=None,
                operations=[],
                fields={"操作范围": "不读取订单，不提交操作"},
                note="需要明确要求查询一笔订单。只写编号、明确不查或同时提到多笔时不会查询。",
            )
        return Preview(
            title="有条件没能识别",
            intent=None,
            operations=[],
            fields={"操作范围": "不允许加购、用券或预约"},
            note=_guidance(query.goal),
            clarification=_budget_question(query.goal),
            estimate=_estimate(query.goal, None),
        )
    if want.kind == "order":
        title = "查询物流"
        fields = {
            "订单": want.order,
            "只查询": "、".join(LABELS[key] for key in want.delivery),
            "操作范围": "只读查询",
        }
        note = (
            "你要求了取件码，模拟号码也会出现在本次运行记录和导出的回放里。"
            if "pickup" in want.delivery
            else "本次不读取取件码。页面和回放只显示上面列出的物流字段。"
        )
    elif want.kind == "compare":
        title = "比较净重"
        fields = {"商品": "、".join(want.products), "操作范围": "只读比较"}
        note = "运行后要打开两件商品的详情，确认哪一款更轻、相差多少克。"
    elif want.kind == "quote":
        title = "试算商品价格"
        fields = {
            "商品": want.products[0],
            "试算数量": f"{want.quantity} 件",
            "操作范围": "只读查价",
        }
        if want.total_limit is not None:
            fields["合计上限"] = f"{want.total_limit} 元"
        elif want.limit is not None:
            fields["单价上限"] = f"每件 {want.limit} 元"
        note = "运行时从商品详情读取标价，按件数试算优惠前合计。不加购、不用券，不确认库存。"
    elif want.kind == "booking":
        title = "模拟预约"
        fields = {
            "活动": "山野观星",
            "人数": f"{want.quantity} 人",
            "首选": want.first,
            "首选满员时": "改约 " + want.backup if want.backup else "停止，不换场次",
        }
        operations.append("reserve")
        note = "只有页面明确显示首选已满，才能尝试指定的备选。最多确认一笔模拟预约。"
    else:
        title = "加购并用券" if want.kind == "coupon" else "加入购物袋"
        fields["商品"] = "有货背包中单价最低的一款" if want.kind == "cheapest" else want.products[0]
        if want.color:
            fields["颜色"] = want.color
        fields["新增数量"] = f"{want.quantity} 件"
        if want.total_limit is not None:
            fields["合计上限"] = f"{want.total_limit} 元（{want.quantity} 件共计）"
        elif want.limit is not None:
            fields["单价上限"] = f"每件 {want.limit} 元"
        else:
            fields["预算"] = "未指定上限"
        operations.append("bag_add")
        if want.kind == "coupon":
            fields["用券"] = "先查会员指南。只给本次加购的商品用券，原有商品或金额不明时停止"
            operations.append("redeem")
        note = "只允许按指定数量加购，不会结账或付款。运行时再核对库存、价格和页面回执。"
    return Preview(
        title=title,
        intent=want,
        operations=operations,
        fields=fields,
        note=note,
        estimate=_estimate(query.goal, want),
    )
