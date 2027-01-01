"""Compare literal row identities before activating a repeated label.

A missing id is never evidence of availability. Both a conditional answer and
its exact status text must occur in the user's condition and the visible row.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from webpilot.models import Observation

_WHEN = ("如果", "若", "如遇", "要是", "万一", "假如", "碰上", "碰到", "遇上", "遇到")
_WHEN_PATTERN = rf"(?:{'|'.join(_WHEN)}|在(?=[\u3400-\u9fff]{{2,16}}的话))"
_STARTS_CONDITION = re.compile(_WHEN_PATTERN)
_BOUNDARY = re.compile(
    rf"[。！？!?;；]|\.(?=\s|$)|[，,](?=\s*(?:{_WHEN_PATTERN}|当|否则|if\b))", re.I
)
_TIME_ONLY = re.compile(
    r"[，,。！？!?;；]\s*(?:麻烦|请)?(?:只|直接)?(?:回答|回复|返回|回|给|告诉)(?:我)?"
    r"(?:一?个)?(?:具体|准确)?(?:时间|时刻)(?:即可|就好|就行)?[。！!]?$"
)
_PARTS = re.compile(r"[\s·•/|，,:：。；;！!?？、（）()【】《》“”「」]+")
_WORD = re.compile(r"(?:[\u3400-\u9fff]{2,20}|[A-Za-z][A-Za-z0-9-]{2,28})")
_EXCEPTION = re.compile(
    rf"{_WHEN_PATTERN}\s*(?P<condition>[^，,。；;！？!?]{{2,80}}?)(?:的话)?"
    r"\s*[，,]?\s*(?:那就|就|请)?(?:直接|仅需|只需|仅|只)?"
    r"(?:回答|回复|返回|输出|告诉我|回我|回|答|说)\s*[:：]?\s*"
    r"""(?P<opening>[“「‘"']?)(?P<status>[\u3400-\u9fff]{2,12})(?P<closing>[”」’"']?)"""
    r"(?:就好|即可|就行)?[。.]?"
)
_QUOTES = {"": "", "“": "”", "「": "」", "‘": "’", '"': '"', "'": "'"}
_SIGNAL = re.compile(
    r"^(?:页面(?:上)?|网页(?:上)?)?(?:已(?:经)?)?(?:明确)?(?:表示|标明|显示|说明|写着|标注为)"
)
_SUBJECT = re.compile(
    r"(?:目标|该|此|这一|这)(?:对象|作者|书目|记录|条目|区域|场馆|站点|线路|地点|门店|场次|行|项)"
)
_REFERENCE = re.compile(r"(?:目标|该|此|这一|这)([\u3400-\u9fff]{2,6})")
_UNCERTAIN_STATUS = re.compile(
    r"^(?:并非|并未|不|未显示|未见|没有|非|否认|曾经|曾|此前|之前|原为|历史|原状态|"
    r"上次|旧状态|原先|可能|预计|若|如果|假设|已?取消|已?恢复|现已恢复|已?解除|已失效|已过期|"
    r"已?重新|现为|已变更|改为|正常|已开放|现已开放|计划|仅在|如遇)"
)
_AMBIGUOUS = re.compile(
    r"不|别点|别选|别查|别看|排除|除外|除了|而非|比较|对比|分别|或|任一|同时|然后|依次|其他|另一个"
    r"|\b(?:not|except|or|compare|both|then|other|avoid)\b",
    re.I,
)
_CJK_LEFT = re.compile(
    r"(?:^|[^\u3400-\u9fff]|查看|选择|选出|选中|查阅|打开|点击|找到|查询|搜索|查找|进入|访问|"
    r"获取|关于|想知道|请问|想问|告诉我|看看|查查|问问|瞧瞧|[看查问](?:一下|下)|帮我[查看]|"
    r"(?:打听|了解|确认)(?:一下|下)?|^(?:今天|今日|今晚|今早|上午|下午|晚上))$"
)
_CJK_RIGHT = re.compile(
    r"^(?:$|[^\u3400-\u9fff]|的|写的|所著|著的|编著的|这一行|对应|是否|能否|"
    r"(?:星期|周)[一二三四五六日天](?:的)?(?:几点|几时|何时|什么时候|最[早晚]一[班趟]|首[班趟]|末[班趟]|第一[班趟]|最后一[班趟])|"
    r"(?:今天|今日|今晚|这期|本期)?(?:早上|上午|中午|下午|晚上)?"
    r"(?:几点|几时|何时|什么时候|最[早晚]一[班趟]))"
)
_ANSWER = re.compile(r"^(?:最后|最终)?只(?:回答|返回|输出)[^。！？!?;；]{1,100}(?:[。！？!?;；]|$)")
_ALTERNATIVE = re.compile(
    r"改选|可以选|改为|改用|备选|候补|退而|点击|打开|另选|去往|跳转|进入|替代|"
    r"换一|改查|改去|另一个|别的|再查|再看|再选|再去"
)
_AUTHOR = re.compile(r"(?:写的|所著|著的|编著的)")
_BYLINE = {"著", "编著", "撰", "著作"}
_ORIGIN = re.compile(r"^https://[^/?#\s]+/")


@dataclass(frozen=True, slots=True)
class RowMatch:
    phrase: str
    target: int | None
    others: tuple[int, ...]
    exception: str
    disabled: int | None = None

    def reminder(self) -> str:
        if self.target is not None:
            return f"同名入口中，指令点名的“{self.phrase}”在 [{self.target}] 所在行。不要借用其他行的编号。"
        if self.exception:
            # _exception requires the exact requested literal in the condition,
            # the reply clause and the matching row. The planner still decides.
            return (
                f"目标“{self.phrase}”所在行显示“{self.exception}”，与指令中给出的状态相同。"
                f"请核实用户条件。若满足，回答这个状态就已完成任务。"
                f"用 finish 提交答案，target 为 null，value 为“{self.exception}”。"
            )
        if self.disabled:
            return (
                f"目标“{self.phrase}”所在行的 [{self.disabled}] 已禁用。"
                "不要借用其他行的编号，仅凭禁用不能确定原因。请阅读该行状态。"
            )
        intro = f"指令点名的“{self.phrase}”所在行没有操作编号。不要借用其他行的编号。"
        return intro + "仅凭缺少编号不能判断原因。请核对当前行的可见状态。"


def _mentions(request: str, word: str) -> bool:
    if word.isascii():
        return bool(re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", request, flags=re.ASCII))
    before, found, after = request.partition(word)
    return bool(found and _CJK_LEFT.search(before) and _CJK_RIGHT.search(after))


def condition_status(tail: str, phrase: str) -> str:
    """Resolve an omitted subject only after match_row proves unique ownership.

    Validate the whole clause. A description of another object, past status,
    negation or extra condition must not become a suggestion to finish.
    """
    if not (reply := _EXCEPTION.fullmatch(tail)):
        return ""
    if _QUOTES[reply["opening"]] != reply["closing"]:
        return ""
    status = reply["status"]
    condition = reply["condition"].strip()
    if status == phrase or not condition.endswith(status):
        return ""
    subject = _SIGNAL.sub("", condition.removesuffix(status).strip(), count=1).strip()
    if subject and subject != phrase and not _SUBJECT.fullmatch(subject):
        # A shortened reference such as “该窗口” must be an actual suffix of
        # the named entity. An arbitrary noun after “该” could be another place.
        referent = _REFERENCE.fullmatch(subject)
        if not referent or not phrase.endswith(referent[1]):
            return ""
    return status


def _exception(tail: str, words: list[str], phrase: str) -> str:
    status = condition_status(tail, phrase)
    if not status or words.count(status) != 1:
        return ""
    if any(_UNCERTAIN_STATUS.match(w) for w in words if w not in (phrase, status)):
        return ""
    return status


def _identities(request: str, fields: list[list[str]]) -> list[str]:
    """Use a shared field, never any arbitrary word anywhere in a row."""
    if _AUTHOR.search(request):
        # The byline may move when a new badge or category is prepended.
        bylines = [
            [row[i - 1] for i, token in enumerate(row) if i and token in _BYLINE] for row in fields
        ]
        if any(bylines):
            return [hits[0] for hits in bylines] if all(len(hits) == 1 for hits in bylines) else []
    for group in zip(*fields, strict=False):
        if len(set(group)) > 1:
            return list(group)
    return []


def split_request(goal: str) -> tuple[str, str]:
    """Separate the initial request from a sentence or conditional continuation."""
    request, *rest = _BOUNDARY.split(_TIME_ONLY.sub("", goal), maxsplit=1)
    return request, rest[0].strip() if rest else ""


def _directory_label(obs: Observation) -> str:
    """Recognise a complete list of same-origin links, optionally with disabled rows.

    This path has no separate screenshot-confirmed or unnumbered label. Require
    a one-to-one match between visible controls, DOM rows and accessibility text.
    Never infer relatedness from a repeated control name alone.
    """
    if "ax" not in obs.channels or not 2 <= len(obs.elements) <= 12 or len(obs.tabs) > 1:
        return ""
    name = obs.elements[0].name
    origin = _ORIGIN.match(obs.url)
    if not origin or not name or obs.text.count(name) != len(obs.elements):
        return ""
    body = " ".join(obs.text.split())
    accessible = set(obs.ax.splitlines())
    addresses = set()
    for e in obs.elements:
        if (
            e.name != name
            or e.text != name
            or e.role not in {"link", "button"}
            or e.center_covered
            or not e.visible
            or e.sensitive
            or e.listener
            or e.popup
            or not e.context.endswith(" " + name)
            or body.count(e.context) != 1
            or f"[{e.id}] {e.role} {name}" not in accessible
        ):
            return ""
        if not e.disabled:
            if (
                e.role != "link"
                or not e.href.startswith(origin[0])
                or e.href == obs.url
                or e.href in addresses
            ):
                return ""
            addresses.add(e.href)
    return name if len(addresses) >= 2 else ""


def _separate_terms(
    obs: Observation, name: str, rows: list[tuple[int | None, str]], words: list[str]
) -> bool:
    """Require complete term/definition pairs before distinguishing nested names.

    In free text, "South" could be a fragment of "South Annex". A definition
    list can explicitly declare *both* names as independent terms. Require each
    term, its visible status and its own link or label in both readings.
    """
    if "ax" not in obs.channels or len(words) != len(set(words)):
        return False
    lines = obs.ax.splitlines()
    terms = [line[6:] for line in lines if line.startswith("term: ")]
    if sorted(terms) != sorted(words) or obs.text.count(name) != len(terms):
        return False
    visible = " ".join(obs.text.split())
    for (number, row), word in zip(rows, words, strict=True):
        i = lines.index("term: " + word)
        if i + 2 >= len(lines) or not lines[i + 1].startswith("definition: "):
            return False
        status = lines[i + 1].removeprefix("definition: ")
        action = f"[{number}] link {name}" if number else f"definition: {name}"
        if (
            lines[i + 2] != action
            or not status
            or row != f"{word} {status} {name}"
            or visible.count(row) != 1
            or any(w in status or w in name for w in words)
        ):
            return False
    return True


def _styled_names(obs: Observation, label: str, identities: list[str]) -> bool:
    """A semantic emphasis tag may add a role prefix to *every* row name.

    Match the complete sequence of name, action and row text in both readings.
    Never strip role prefixes from arbitrary prose or unrelated controls.
    """
    if len(identities) != len(set(identities)) or len(identities) != len(obs.elements):
        return False
    body = obs.text.splitlines()
    tree = obs.ax.splitlines()
    if body and tree and tree[0] == "heading: " + body[0]:
        body, tree = body[1:], tree[1:]
    if len(body) != 2 * len(identities) or len(tree) != 3 * len(identities):
        return False
    for i, (el, word) in enumerate(zip(obs.elements, identities, strict=True)):
        if (
            el.role != "link"
            or el.disabled
            or el.context != word + " " + label
            or body[2 * i : 2 * i + 2] != [word, label]
            or tree[3 * i] not in ("strong: " + word, "emphasis: " + word)
            or tree[3 * i + 1 : 3 * i + 3] != [f"[{el.id}] link {label}", el.context]
        ):
            return False
    return True


def match_row(goal: str, obs: Observation) -> RowMatch | None:
    """Require one explicit target across the entire set of same-label rows."""
    if "dom" not in obs.channels or obs.modal or obs.truncated:
        return None
    label = "" if obs.unnumbered else _directory_label(obs)
    if not label and not obs.unnumbered:
        return None
    request, tail = split_request(goal)
    request = re.sub(r"^能不能(?=替我|帮我|请你)", "", request)
    tail = _ANSWER.sub("", tail, count=1).strip()
    if (
        not request
        or _AMBIGUOUS.search(request)
        or (tail and (not _STARTS_CONDITION.match(tail) or _ALTERNATIVE.search(tail)))
    ):
        return None
    matches = []
    names = [label] if label else list(dict.fromkeys(item.name for item in obs.unnumbered))
    for name in names:
        peers = [el for el in obs.elements if el.name == name and el.role in {"link", "button"}]
        if not peers or any(
            not el.context or (el.disabled and not label) or not el.visible or el.sensitive
            for el in peers
        ):
            continue
        lines: list[tuple[int | None, str]] = [(el.id, el.context) for el in peers]
        lines.extend((None, item.row) for item in obs.unnumbered if item.name == name)
        fields = [_PARTS.split(line.replace(name, " ").strip()) for _, line in lines]
        identities = _identities(request, fields)
        if not identities or (
            label
            and any(identity not in obs.ax.splitlines() for identity in identities)
            and not _styled_names(obs, label, identities)
        ):
            continue
        candidates = []
        for i, (number, _) in enumerate(lines):
            words = fields[i]
            word = identities[i]
            if not _WORD.fullmatch(word) or not _mentions(request, word):
                continue
            if any(
                word in other for j, (_, other) in enumerate(lines) if i != j
            ) and not _separate_terms(obs, name, lines, identities):
                continue
            remainder = goal.replace(word, " ")
            if any(
                peer in (remainder if peer in word else goal)
                for j, peer in enumerate(identities)
                if i != j
            ):
                continue
            disabled = number if label and peers[i].disabled else None
            target = None if disabled else number
            exception = _exception(tail, words, word) if target is None else ""
            if disabled and exception not in obs.ax.splitlines():
                exception = ""
            others = tuple(e.id for e in peers if not e.disabled and e.id != number)
            candidates.append(RowMatch(word, target, others, exception, disabled))
        if len(candidates) != 1:
            continue
        matches.extend(candidates)
    return matches[0] if len(matches) == 1 else None


def resolved_group(goal: str, obs: Observation) -> frozenset[int]:
    """Which repeated controls can be distinguished without a screenshot?

    Called only after a DOM+AX read, before the final input channels are set.
    A missing number with no positive status evidence is still ambiguous.
    """
    if not obs.unnumbered and (len(obs.elements) < 3 or not obs.ax):
        return frozenset()
    row = match_row(goal, obs.model_copy(update={"channels": ["dom", "ax"]}))
    if row is None:
        return frozenset()
    if row.target is not None:
        return frozenset((*row.others, row.target))
    return frozenset(row.others) if row.exception else frozenset()
