"""Convert an observation and memory into a compact, bounded model input."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from webpilot.agent.delivery import delivery_hint
from webpilot.agent.facts import COUPON_GOAL
from webpilot.agent.forms import case_conflict, form_status, submission_forbidden
from webpilot.agent.limits import visible_obstacle
from webpilot.agent.memory import TraceMemory
from webpilot.agent.pricing import pricing_hint
from webpilot.agent.recovery import FIELD_EXAMPLE, needs_field_image, visible_field
from webpilot.agent.rows import match_row
from webpilot.agent.tables import row_hint
from webpilot.browser.vision import requested_color, selected_color
from webpilot.lab.writes import COUPON_LABELS, lab_path
from webpilot.models import Element, Observation


@dataclass(frozen=True, slots=True)
class Turn:
    goal: str
    obs: Observation
    memory: TraceMemory
    remaining_steps: int
    remaining_tokens: int
    context: str


def clip(text: str, size: int) -> str:
    if size <= 0:
        return ""
    if len(text) <= size:
        return text
    return text[: size - 1] + "…"


def describe(el: Element) -> str:
    if el.scroll:
        return f"[{el.id}] scroll {el.name[:70]} 位置 {el.scroll.top}/{el.scroll.limit}"
    operation = (
        "select"
        if el.options
        else "fill"
        if el.role
        in {
            "textbox",
            "searchbox",
            "spinbutton",
        }
        else "check"
        if el.role in {"checkbox", "radio"}
        else el.role
    )
    parts = [f"[{el.id}]", operation, (el.name or "(无标签)")[:92]]
    if el.role == "tab" and el.panel_active is not None:
        parts[1] = "click"
        parts.append("区域已展开" if el.panel_active else "区域已收起")
    if el.popup and el.role != "hover":
        parts.append("有弹出菜单")
    if el.disabled:
        parts.append("不可用")
    if not el.visible:
        parts.append("屏幕外")
    if el.checked:
        parts.append("已选中")
    elif el.checked is False and el.role in {"checkbox", "radio", "switch"}:
        parts.append("未选中")
    if el.visual_color:
        parts.append(f"截图测得主色≈{el.visual_color}")
    # The HTML default value "on" is submitted only when checked. Displaying it
    # next to an unchecked box is misleading, especially for small models.
    if el.value and not (el.value == "on" and el.role in {"checkbox", "radio", "switch"}):
        parts.append(f"值={el.value[:65]!r}")
    if el.options:
        parts.append("可选=" + "|".join(el.options)[:145])
    if el.context and el.context not in el.name and el.context != el.value:
        parts.append(f"({el.context[:90]})")
    return " ".join(parts)


def _salience(goal: str, el: Element) -> int:
    return (
        4 * int(bool(el.name) and el.name in goal)
        + 2 * int(el.visible)
        + 3 * int(bool(el.scroll))
        + int(bool(el.value))
        - 4 * int(el.disabled)
    )


def _terms(value: str) -> set[str]:
    terms: set[str] = set()
    for word in re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+(?:[-_][a-z0-9]+)*", value.casefold()):
        if word.isascii():
            if len(word) > 1 or word.isdigit():
                terms.add(word)
        else:
            for width in (2, 3):
                terms.update(word[i : i + width] for i in range(len(word) - width + 1))
    return terms


def rank_controls(goal: str, elements: list[Element]) -> list[Element]:
    """Reserve space for differentiating row text before the prompt is truncated.

    Never select an action here. Common words such as a shared book title should
    not outrank the branch or edition that distinguishes otherwise identical rows.
    """
    repeated = Counter(e.name for e in elements if e.name)
    wanted = _terms(goal)
    hits = {
        e.id: _terms(e.context[:90]) & wanted
        for e in elements
        if e.context and repeated[e.name] > 1 and not e.sensitive
    }
    frequency = Counter(word for words in hits.values() for word in words)

    def score(el: Element) -> float:
        overlap = sum(
            1 / frequency[word]
            for word in sorted(hits.get(el.id, ()))
            if frequency[word] < len(hits)
        )
        return _salience(goal, el) + min(5.0, 3 * overlap)

    return sorted(elements, key=score, reverse=True)


def _text(obs: Observation) -> str:
    if "dom" in obs.channels:
        # Drop lines already represented by a control. Keep prices, status and headings.
        controls = {el.name for el in obs.elements}
        # A different row can display the same action label without a matching
        # control. Keep its status and identity together, even on tight budgets.
        unmatched = [
            f"同名文字「{item.name}」未匹配到编号，所在行原文　{item.row}"
            for item in obs.unnumbered
        ]
        # Catalog rows already include their prices, descriptions and availability.
        rows = [el.context for el in obs.elements if el.role == "link" and el.context]
        lines = [
            line.strip()
            for line in obs.text.splitlines()
            if line.strip()
            and line.strip() not in controls
            and not any(line.strip() in row for row in rows)
        ]
        return "\n".join(unmatched + lines)
    if "ax" in obs.channels:
        return "\n".join(line for line in obs.ax.splitlines() if not re.match(r"^\[\d+\]", line))
    return ""


def arithmetic(goal: str, obs: Observation, memory: TraceMemory) -> str:
    """Sort visible price tags and compare two explicitly requested measurements."""
    if obs.channels == ["vision"]:
        return ""
    if re.search(r"最便宜|最低价|价格最低|cheapest|lowest price", goal, re.I):
        filters = [e for e in obs.elements if e.role == "button" and e.name and e.name in goal]
        if any(not f.checked and f.checked is not None for f in filters):
            return "比较价格前先限定类别，当前列表可能混有其他类别。"
        prices = []
        for el in obs.elements:
            if (
                el.disabled
                or el.role != "link"
                or re.search(r"售罄|缺货|out of stock", el.context, re.I)
            ):
                continue
            if match := re.search(r"[¥￥$]\s*(\d+(?:\.\d+)?)", el.context):
                prices.append((float(match[1]), el.id, el.name))
        if prices:
            return "有货链接按单价升序排列 " + " < ".join(
                f"[{i}] {name[:20]} ¥{p:g}" for p, i, name in sorted(prices)[:8]
            )
    if re.search(r"相差|差值|difference|how much", goal, re.I):
        values: dict[str, int] = {}
        for text in (
            *memory.facts.visible(obs),
            obs.title.split(" · ")[0] + "；" + (obs.text or obs.ax),
        ):
            match = re.search(r"^([^；;]{1,65})[；;][\s\S]{0,520}?净重\s*(\d+)\s*克", text)
            if match and match[1] in goal:
                if match[1] in values and values[match[1]] != int(match[2]):
                    return "同名商品的净重记录有冲突，请核对商品详情和来源再比较。"
                values[match[1]] = int(match[2])
        if len(values) == 2:
            (a, x), (b, y) = sorted(values.items(), key=lambda item: item[1])
            return (
                f"两项净重已取齐，计算结果 {a} {x} 克 < {b} {y} 克，相差 {y - x} 克。"
                "用 finish 提交答案。stop 表示放弃，不能用于回答。"
            )
        if len(values) == 1:
            item, grams = next(iter(values.items()))
            return f"已自动记下{item}净重 {grams} 克，无需填写表单，继续查另一件的详情。"
    return ""


def constraints(goal: str, obs: Observation, memory: TraceMemory) -> str:
    """State reminders are computed from public observations, not task oracles."""
    if obs.channels == ["vision"]:
        return ""
    if obs.modal:
        return (
            "当前为阻塞式弹窗，背景暂时不可操作。若是普通欢迎或公告，请先关闭提示，再继续原任务。"
            "关闭时用 click、对应控件编号和空 value。不得接受授权或确认交易。"
        )
    if obstacle := visible_obstacle(goal, obs, memory.facts):
        return obstacle
    reminders = []
    if obs.image and goal == memory.facts.goal and needs_field_image(goal, obs):
        reminders.append(
            "文字顺序可能与页面排版不同。请在截图上核实所问字段同一行的值。"
            "不要把相邻的字段名当作答案。看不清或有歧义时不要猜。"
        )
    if goal == memory.facts.goal and (delivery := delivery_hint(goal, obs)):
        reminders.append(delivery)
    if goal == memory.facts.goal and (price := pricing_hint(goal, obs)):
        reminders.append(price)
    if (
        memory.time_query
        and goal == memory.facts.goal
        and (hint := memory.time_query.reminder(obs))
    ):
        reminders.append(hint)
    if row := match_row(goal, obs):
        reminders.append(row.reminder())
    elif obs.unnumbered and "dom" in obs.channels:
        reminders.append(
            "同名入口可能属于不同条目。请核对条目和状态，不要借用另一行的编号。"
            "没有编号本身不能说明原因。如果页面明确满足用户给出的例外条件，请按要求作答。"
        )
    if form := form_status(goal, obs):
        reminders.append(form.message)
    if matches := case_conflict(goal, obs):
        exact = matches[0]
        if exact.visible and not exact.disabled:
            reminders.append(f"同页有仅大小写不同的控件。与引号内大小写完全相符的是 [{exact.id}]。")
        else:
            reminders.append("大小写完全匹配的控件当前不可操作，不要改选大小写不同的入口。")
    if re.search(r"\bthen (?:click|press)\b|然后点击|再按下", goal, re.I):
        done = next((item for item in reversed(memory.recent) if item.ok), None)
        if done:
            reminders.append(
                f"这是有顺序的操作。已执行 {done.action}，根据原目标继续下一项，勿从头开始。"
            )
        else:
            reminders.append("这是按顺序操作的任务。先执行第一项，一步只点一次。")
    color = requested_color(goal)
    if color:
        selected = selected_color(obs.text or obs.ax)
        if selected and selected != color:
            reminders.append(f"已选{selected}与要求的{color}不符，先更正并复核，不要加购。")
        elif selected:
            reminders.append(f"{color}已选中，无需重复点击。")
        candidates = [e for e in obs.elements if e.visual_color == color]
        if len(candidates) == 1 and selected != color:
            reminders.append(f"截图像素中 [{candidates[0].id}] 最接近{color}，选中后核实文字反馈。")
    if re.search(r"只读|只需读取|直接回答|读取.*标题|what is the title", goal, re.I):
        reminders.append(
            "这是只读问答。若答案已经可见，用 finish 返回原文，target 为空。stop 代表失败。"
        )

        if "ax" in obs.channels:
            headings = [x for x in obs.ax.splitlines() if x.startswith("heading: ")]
            if headings:
                reminders.append("页面可访问性树中的标题 " + " / ".join(headings[:6]))

    if helper := arithmetic(goal, obs, memory):
        reminders.append(helper)
    if COUPON_GOAL.search(goal):
        coupon = memory.facts.coupon(obs)
        if coupon.conflict:
            reminders.append("存在多种优惠码，先核实来源和适用活动，不要直接填入。")
        elif coupon.expired:
            reminders.append("先前优惠码已失效，请回到原页面核对最新可用值。")
        elif coupon.value:
            fields = [
                el for el in obs.elements if el.role == "textbox" and el.name in COUPON_LABELS
            ]
            if len(fields) > 1 or (fields and (fields[0].sensitive or obs.truncated)):
                reminders.append("无法唯一核实当前优惠码输入框，请重新观察。")
            elif fields and fields[0].visible and not fields[0].disabled:
                field = fields[0]
                value = field.value.strip()
                prior_fill = any(row.filled_field == (obs.url, field.name) for row in memory.recent)
                if value == coupon.value:
                    if submission_forbidden(goal) and "已使用" not in (obs.text or obs.ax):
                        reminders.append(
                            "当前输入框已填入最新优惠码，符合填写要求。用户明确要求不提交。"
                            "不要点击“使用”或按回车。如已满足其余要求，用 finish 如实报告填写状态。"
                        )
                    elif "已使用" not in (obs.text or obs.ax):
                        reminders.append("当前输入框已填入最新优惠码，页面未显示用券回执。")
                elif not value and not prior_fill:
                    reminders.append(f"已查到并保存优惠码 {coupon.value}，无需再查。")
                elif "已使用" not in (obs.text or obs.ax):
                    status = "已有值与最新优惠码不同" if value else "当前为空"
                    reminders.append(
                        f"优惠码输入框 [{field.id}] {status}，尚未填入当前有效码。"
                        f"最新优惠码是 {coupon.value}。如需填入，用 fill 并回读，不要提前报告完成。"
                    )
            else:
                reminders.append(f"已查到并保存优惠码 {coupon.value}，无需再查。")
    if amount := re.search(r"(\d+)\s*(?:个名额|件|人|位)", goal):
        for el in obs.elements:
            if el.options and re.search("数量|人数", el.name) and el.value != amount[1]:
                reminders.append(
                    f"{el.name}现在为 {el.value}，要求为 {amount[1]}，用 select 调整。"
                )
    if re.search("加入购物|加购", goal):
        if re.search(r"购物[车袋]\s*0\b", obs.text or obs.ax):
            reminders.append("购物袋还是空的，需在商品页完成加购才能查看小计。")
        elif "已加入购物" in (obs.text or obs.ax):
            reminders.append("已成功加入，尚未打开购物袋，需查看购物袋中的实际金额。")
    if (
        "商品小计" in (obs.text or obs.ax)
        and lab_path(obs) == "/bag"
        and re.search(r"(?:回答|告诉|给出|报告)[^。！？\n]{0,28}小计", goal)
        and not re.search(r"只|仅|不要|不用|无需|不必|别|格式|原样|省略", goal)
    ):
        item = re.search(r"(商品名称|所选颜色|颜色|品名)(?:和|与|及|、)小计", goal)
        identity = f"同时回答{item[1]}。" if item else ""
        reminders.append(
            f"核对购物袋后，回答时请在金额前写明“小计”，不要把单价当成小计。{identity}"
        )
    if re.search("预约|报名", goal) and memory.step == 0:
        related = [
            f"[{e.id}] {e.name}"
            for e in obs.elements
            if e.role == "link" and re.search("预约|活动|报名", e.name)
        ]
        if related:
            reminders.append("可能相关的导航链接 " + "、".join(related[:4]))
    if memory.replan:
        reminders.append("重新规划，避免重试错误步骤。" + memory.replan)
    return clip(" ".join(reminders), 360)


def make_context(
    goal: str,
    obs: Observation,
    memory: TraceMemory,
    max_chars: int,
    remaining_steps: int,
) -> str:
    """Priority budgets cap long histories while retaining the goal separately."""
    header = [f"第 {memory.step + 1} 步，还可决策 {remaining_steps} 次。"]
    if obs.channels != ["vision"]:
        header.append(f"当前页 {obs.title[:100]} {obs.url[:180]}")
        if obs.modal:
            header.append("弹窗正在遮挡页面，以下只列出弹窗内控件。")
    if any(el.scroll for el in obs.elements):
        header.append(
            "截图中带 ↕ 的编号表示滚动区域，用 scroll 配合 target，value 写 down 或 up。"
            if obs.channels == ["vision"]
            else "标为 scroll 的编号只能用来滚动对应区域。target 写区域编号，value 写 down 或 up。若滚动整页则 target 留空。"
        )
    if (obs.channels != ["vision"] and any(el.popup for el in obs.elements)) or re.search(
        r"悬停|鼠标移到|\bhover\b", goal, re.I
    ):
        header.append("用 hover 和控件编号悬停，value 为空。展开菜单后再按新编号操作。")
    if len(obs.tabs) > 1:
        header.append(
            "标签页 "
            + " | ".join(
                f"{t.id} {'当前' if t.current else ''}"
                + (f" {t.title[:45]}" if obs.channels != ["vision"] else "")
                for t in obs.tabs
            )
        )
    if memory.replan:
        header.append("上步反馈，需要重新规划 " + memory.replan[:160])
    if memory.plan:
        header.append("现有计划 " + " → ".join(memory.plan)[:230])
    if obs.channels == ["vision"] and memory.visual_notes:
        header.append(
            "未经核验的截图摘录 "
            + " | ".join(reversed(memory.visual_notes))[: min(440, max_chars // 5)]
        )
    elif obs.channels != ["vision"] and memory.facts and (notes := memory.facts.visible(obs)):
        header.append("从页面摘录的事实 " + " | ".join(reversed(notes))[: min(620, max_chars // 5)])
    filter_history = memory.facts.history_filter(obs)
    meta = clip(filter_history("\n".join(header)), max_chars // 3)
    recent = [item.line() for item in reversed(memory.recent)]
    if memory.compressions:
        recent.append(memory.summary())
    history = (
        clip(
            filter_history("最近轨迹（新到旧）\n" + "\n".join(recent)),
            max_chars // 5,
        )
        if recent
        else ""
    )
    evidence = clip(filter_history(constraints(goal, obs, memory)), max_chars // 7)
    page_space = max_chars - len(meta) - len(history) - len(evidence) - 75
    controls, body = "", ""
    complete = False
    if obs.channels != ["vision"]:
        ranked = rank_controls(goal, obs.elements)
        by_id = {el.id: describe(el) for el in ranked}
        content = _text(obs)
        control_limit = max(page_space - len(content), int(page_space * 0.64))
        selected: list[int] = []
        available = control_limit
        for el in ranked:
            length = len(by_id[el.id]) + 1
            if length <= available:
                selected.append(el.id)
                available -= length
        controls = "\n".join(by_id[idx] for idx in sorted(selected))
        if len(selected) != len(ranked) or obs.truncated:
            controls += "\n(部分控件未列出，可滚动或搜索)"
        body = clip(content, page_space - len(controls))
        complete = len(selected) == len(ranked) and body == content
    sections = [
        meta,
        history,
        "页面内容\n" + body if body else "",
        "控件编号\n" + controls if controls else "",
        "截图中蓝底白字为控件编号" if obs.image else "",
        "当前进度 " + evidence if evidence else "",
    ]
    prompt = "\n".join(s for s in sections if s)
    if (
        memory.facts.goal == goal
        and complete
        and (choice := memory.panels.choose(goal, obs))
        and len(prompt) + len(choice.message) + 1 <= max_chars
    ):
        prompt += "\n" + choice.message
    if obs.grid_shapes and body and body == _text(obs):
        # Keep the entire original page and never include a clipped row.
        extra = row_hint(goal, obs)
        if extra and len(prompt) + len(extra) + 1 <= max_chars:
            prompt += "\n" + extra
    if memory.facts.goal == goal and (field := visible_field(goal, obs)) and body == _text(obs):
        # Never truncate a quoted field or replace the page to make room for a hint.
        extra = field.reminder()
        if memory.retry_field_on == (obs.url, obs.fingerprint):
            extra += "\n" + FIELD_EXAMPLE
        if len(prompt) + len(extra) + 1 <= max_chars:
            prompt += "\n" + extra
    return clip(prompt, max_chars)
