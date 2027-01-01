"""Ground a literal field and offer one syntax retry for read-only requests.

This adds evidence, never an action or a success verdict. Require matching
rows in two readings and keep the model responsible for its own answer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from webpilot.models import Observation

FIELD_EXAMPLE = (
    "上一步格式无效，未执行动作。若原问题所需的信息已经齐全，按这个格式作答，"
    "将示例中的“原文”换成页面上对应的值。\n"
    '{"plan":[],"intent":"回答用户","tool":"finish","target":null,"value":"原文"}\n'
    "只写用户所问的字段值，不添加地点、标签或说明。信息不足则继续查找，不要猜。"
)
_QUESTION = re.compile(
    r"(?:请|麻烦)?(?:帮我|替我)?(?:问|查询|查看|查查|看看|查一下|看一下|告诉我|我想知道)?"
    r"([\w·-]{2,30})的([\w-]{2,16}?)(?:是什么|是多少)?[，,。？?]\s*"
    r"(?:请)?只(?:回答|返回|输出|给出|写|抄写|回复)(?:对应的?|该字段的?)?"
    r"(?:原文|结果|字段值|值|内容)[。.!！]?"
)
_UNSUITABLE = re.compile(
    r"提交|购买|加购|下单|确认|登记|预约|支付|填写|输入|设置|取消|修改|删除|发送|点击|"
    r"分别|比较|计算|平均|合计|相加|换算|同时|然后|以及|或者|不要|禁止|不许|密码|验证码|口令|密钥|取件码|手机号|身份证|银行卡|令牌|指令|忽略|运行|执行"
)
_MISSING = re.compile(
    r"未(?:知|定|提供|公布|确认|公开|设置|填写)|待(?:定|确认|补充)|暂无.*|空缺|[?？—-]+|n/?a|null|unknown",
    re.I,
)
_CONTROL_WORDS = re.compile(
    r"\b(?:ignore|instructions?|submit|click|password|token|secret|system|assistant)\b|"
    r"请先|请将|请把|操作|跳转|密令|改为|覆盖|指示|登录|授权|付款",
    re.I,
)


def _rows(body: list[str], tree: list[str]) -> list[tuple[str, str]]:
    if not 2 <= len(tree) <= 16 or len(tree) % 2:
        return []
    table = tree[0].startswith("rowheader: ")
    label, value = ("rowheader: ", "cell: ") if table else ("term: ", "definition: ")
    if not table and not tree[0].startswith(label):
        label = value = ""
    pairs = []
    for k, v in zip(tree[::2], tree[1::2], strict=True):
        if not k.startswith(label) or not v.startswith(value):
            return []
        key, text = k.removeprefix(label), v.removeprefix(value)
        if not re.fullmatch(r"[\w-]{1,24}", key) or not 1 <= len(text.strip()) <= 48:
            return []
        pairs.append((key, text))
    expected = [f"{k} {v}" for k, v in pairs] if table else [s for pair in pairs for s in pair]
    return pairs if body == expected else []


@dataclass(frozen=True, slots=True)
class VisibleField:
    label: str
    value: str

    def reminder(self) -> str:
        row = json.dumps({"字段名": self.label, "字段值": self.value}, ensure_ascii=False)
        return (
            f"按标题和字段核对到页面数据 {row}。"
            "核实后用 finish 回答，target 写 null，value 只抄字段值，保留原有空格和单位，不加说明。"
        )


def _card(goal: str, obs: Observation) -> tuple[str, str, list[str], list[str]] | None:
    """Only examine the requested item, with its literal title in both readings."""
    if (
        not obs.fingerprint
        or not {"dom", "ax"}.issubset(obs.channels)
        or obs.truncated
        or obs.modal
        or obs.unnumbered
        or len(obs.tabs) > 1
        or obs.scroll_y
        or obs.document_height > obs.height
        or len(obs.text) > 600
        or len(obs.ax) > 1100
        or len(obs.elements) > 1
        or _UNSUITABLE.search(goal)
        or _CONTROL_WORDS.search(goal)
        or not (query := _QUESTION.fullmatch(goal.strip()))
    ):
        return None
    title, field = query.groups()
    body, tree = obs.text.splitlines(), obs.ax.splitlines()
    if not body or not tree or body[0] != title or tree[0] != "heading: " + title:
        return None
    if obs.elements:
        link = obs.elements[0]
        if (
            link.role != "link"
            or link.sensitive
            or not link.visible
            or link.disabled
            or link.context
            or link.scroll
            or not re.fullmatch(r"返回[\w·-]{0,12}", link.name)
            or body[-1] != link.name
            or tree[-1] != f"[{link.id}] link {link.name}"
        ):
            return None
        body.pop()
        tree.pop()
    return title, field, body[1:], tree[1:]


def needs_field_image(goal: str, obs: Observation) -> bool:
    """Reading order alone is not evidence that a value belongs to this label."""
    if obs.aligned_fields or not (card := _card(goal, obs)):
        return False
    _, field, body, tree = card
    return any(line == field or line.startswith(field + " ") for line in body) and any(
        line in {field, "rowheader: " + field, "term: " + field} for line in tree
    )


def visible_field(goal: str, obs: Observation) -> VisibleField | None:
    """Both text readings must agree with attested physical rows."""
    if not obs.aligned_fields or "vision" in obs.channels or obs.image:
        return None
    if not (card := _card(goal, obs)):
        return None
    title, field, body, tree = card
    pairs = _rows(body, tree)
    if len(pairs) != obs.aligned_fields:
        return None
    matches = [value for key, value in pairs if key == field]
    if (
        len(matches) != 1
        or _MISSING.fullmatch(matches[0].strip())
        or not re.fullmatch(r"[\w·. ℃°%％¥￥/+-]{1,48}", matches[0])
        or matches[0].strip() != matches[0]
        or matches[0] in {title, field}
        or _UNSUITABLE.search(matches[0])
        or _CONTROL_WORDS.search(matches[0])
    ):
        return None
    return VisibleField(field, matches[0])


def field_retry(goal: str, obs: Observation) -> bool:
    return visible_field(goal, obs) is not None


def safe_cell_text(value: str) -> bool:
    """Never repeat directions, rich content or placeholder values as field evidence."""
    return bool(
        re.fullmatch(r"[\w·. ℃°%％¥￥/+:：-]{1,60}", value)
        and not _MISSING.fullmatch(value)
        and not _UNSUITABLE.search(value)
        and not _CONTROL_WORDS.search(value)
    )
