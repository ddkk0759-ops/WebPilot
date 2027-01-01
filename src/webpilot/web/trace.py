"""Read a portable WebPilot trace without extracting files or opening a journal."""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from pathlib import Path

from PIL import Image
from pydantic import ValidationError

from webpilot.agent.completion import ReceiptTracker
from webpilot.config import LAB_ORIGIN
from webpilot.models import Status, Step, Tool, Usage
from webpilot.storage import RunView

MIB = 1024 * 1024
LIMIT = 96 * MIB
FRAME_NAME = re.compile(r"frames/[0-9]{3}\.jpg")


def _members(bundle: zipfile.ZipFile) -> set[str]:
    infos = bundle.infolist()
    names = {m.filename for m in infos}
    if not {"run.json", "trace.jsonl"} <= names:
        raise ValueError("轨迹包缺少 run.json 或 trace.jsonl")
    if len(infos) != len(names) or len(infos) > 102:
        raise ValueError("轨迹包内的文件重复或数量过多")
    if sum(m.file_size for m in infos) > LIMIT:
        raise ValueError("轨迹数据超过 96 MiB")
    for info in infos:
        name = info.filename
        if name != info.orig_filename or (
            name not in {"run.json", "trace.jsonl"} and not FRAME_NAME.fullmatch(name)
        ):
            raise ValueError("轨迹包中存在非预期文件")
        if (
            info.compress_type not in {zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED}
            or info.flag_bits & 1
        ):
            raise ValueError("仅支持 WebPilot 导出的普通 ZIP 轨迹包")
        if info.file_size > {"run.json": MIB, "trace.jsonl": 64 * MIB}.get(name, 8 * MIB):
            raise ValueError("轨迹包中的单个文件过大")
    return names - {"run.json", "trace.jsonl"}


def _attach(bundle: zipfile.ZipFile, step: Step, frames: set[str], record: bool) -> None:
    observation = step.observation
    if observation.preview is not None or observation.image is not None:
        raise ValueError("轨迹 JSON 不应包含内嵌图像")
    if not step.frame:
        if step.frame is not None or record:
            raise ValueError(f"第 {step.index} 步缺少截图引用")
        return
    name = f"frames/{step.index:03}.jpg"
    if not record or step.frame != name or name not in frames:
        raise ValueError(f"第 {step.index} 步的截图不匹配")
    frames.remove(name)
    data = bundle.read(name)
    try:
        with Image.open(io.BytesIO(data), formats=["JPEG"]) as image:
            if image.size != (observation.width, observation.height) or max(image.size) > 4096:
                raise ValueError("轨迹中的截图尺寸与页面不匹配")
            image.load()
    except (Image.DecompressionBombError, OSError, SyntaxError):
        raise ValueError(f"第 {step.index} 步的 JPEG 截图损坏") from None
    observation.preview = data


def _validate(view: RunView, steps: list[Step]) -> None:
    result = view.result
    if (
        not re.fullmatch(r"[a-f0-9]{32}", view.id)
        or not result
        or not view.status.terminal
        or result.status != view.status
        or result.id != view.id
        or result.metrics != view.metrics
        or result.goal != view.request.goal
    ):
        raise ValueError("任务编号、目标或最终状态不一致")
    for check in [result.check, *(step.check for step in steps)]:
        if check and (hint := check.field_clarification):
            query = view.request.verify_field
            if not query or not hint.applies_to(query) or result.engine != "playwright":
                raise ValueError("补充条件提示与原任务不一致")
        if check and (proof := check.field_evidence):
            query = view.request.verify_field
            if (
                not query
                or query.name != proof.name
                or query.where != proof.where
                or result.engine != "playwright"
            ):
                raise ValueError("字段位置与原任务的核验条件不一致")
    if (
        len(steps) != view.metrics.steps
        or len(steps) > view.request.budget.steps
        or sum(step.replan for step in steps) != view.metrics.replans
        or sum(step.outcome.relocated for step in steps) != view.metrics.relocations
        or sum(bool(s.decision and s.decision.reused) for s in steps)
        != view.metrics.navigation_reuses
        or sum(bool(s.decision and s.decision.receipt_answer) for s in steps)
        != view.metrics.receipt_answers
    ):
        raise ValueError("步骤或恢复次数与汇总不一致")
    if review := result.write_review:
        effect = steps[-1].outcome.effect if steps else None
        if (
            result.engine != "playwright"
            or view.request.start_url
            or result.status == Status.SUCCEEDED
            or review.index > view.request.budget.steps
            or review.index != len(steps) + int(not review.recorded)
            or (
                review.recorded
                and (
                    not effect or effect.status != "unknown" or effect.operation != review.operation
                )
            )
            or (not review.recorded and effect and effect.status == "unknown")
        ):
            raise ValueError("未确认写入提示与步骤不一致")
    receipts = ReceiptTracker(view.request) if view.request.finish_from_receipt else None
    for i, step in enumerate(steps):
        if (
            step.decision
            and step.decision.receipt_answer
            and (
                not receipts
                or result.engine != "playwright"
                or receipts.propose(step.observation) != step.decision
                or step.usage != Usage()
                or step.outcome.effect
                or not step.check
                or step.outcome.code not in {"verified", "verification_failed", "unverified"}
                or (
                    step.outcome.ok
                    and (
                        i + 1 != len(steps)
                        or step.decision.action.value != result.answer
                        or not step.check.passed
                        or not step.check.independent
                    )
                )
            )
        ):
            raise ValueError("无法从相邻的页面回执复核本机答案或零调用记录")
        if receipts:
            receipts.record(step.observation, step.decision, step.outcome)
        if step.context:
            for ref in step.context.sources:
                if ref.step > i or ref.quote not in step.context.text:
                    raise ValueError("摘录缺少有效的上文或来源步骤")
                original = steps[ref.step - 1].observation
                if original.channels == ["vision"] or ref.quote not in (
                    original.text or original.ax
                ):
                    raise ValueError("来源步骤没有对应的页面原文")
        effect = step.outcome.effect
        if effect and bool(effect.approval) != (
            view.request.confirm_writes and effect.status in {"confirmed", "rejected", "unknown"}
        ):
            raise ValueError("提交确认与写入记录不一致")
        if (
            effect
            and effect.approval_ms
            and (not effect.approval or effect.approval_ms > step.execute_ms + 1)
        ):
            raise ValueError("提交确认耗时与步骤不一致")
        if effect and effect.status == "unknown":
            expected = (
                {Status.CANCELLED, Status.TIMEOUT}
                if effect.interruption == "task_ended"
                else {Status.UNVERIFIED}
            )
            if i + 1 != len(steps) or step.replan or view.status not in expected:
                raise ValueError("未确认写入后不应继续执行")
        if (
            step.decision
            and step.decision.evidence_stop
            and (
                not view.request.stop_on_evidence
                or result.engine != "playwright"
                or not step.observation.url.startswith(LAB_ORIGIN + "/")
                or view.status not in {Status.FAILED, Status.CANCELLED, Status.TIMEOUT}
                or step.decision.action.tool != Tool.STOP
                or step.decision.action.value != step.outcome.detail
                or step.outcome.code != "stopped"
                or step.outcome.ok
                or step.outcome.effect
                or step.replan
                or step.usage.tokens
                or step.usage.calls
                or step.usage.images
                or i + 1 != len(steps)
            )
        ):
            raise ValueError("提前停止必须有本地页面和零调用的末步记录")
        if step.decision and step.decision.reused:
            previous = steps[i - 1].outcome.effect if i else None
            action = step.decision.action
            target = step.observation.element(action.target)
            if (
                not view.request.reuse_navigation
                or not previous
                or previous.operation != "bag_add"
                or previous.status != "confirmed"
                or previous.interruption
                or action.tool != Tool.CLICK
                or not target
                or target.role != "link"
                or target.href != LAB_ORIGIN + "/bag"
                or step.outcome.effect
                or step.usage.tokens
                or step.usage.calls
                or step.usage.images
            ):
                raise ValueError("导航复用缺少有效回执、目标或零调用记录")
    # A time limit can end a run after charging for a call but before saving a step.
    for field in ("calls", "input_tokens", "output_tokens", "images"):
        parts = [getattr(step.usage, field) for step in steps]
        total = getattr(view.metrics.usage, field)
        if (
            any(n < 0 for n in parts)
            or sum(parts) > total
            or (view.status == Status.SUCCEEDED and sum(parts) != total)
        ):
            raise ValueError("模型用量与步骤不一致")
    if view.status == Status.SUCCEEDED and (
        not steps
        or not steps[-1].outcome.ok
        or not result.check
        or not result.check.independent
        or not result.check.passed
        or result.check != steps[-1].check
    ):
        raise ValueError("成功状态缺少一致的独立验收记录")


def read_trace(source: Path) -> tuple[RunView, list[Step]]:
    """Validate local consistency only. The archive is not evidence of its own origin."""
    if not source.is_file():
        raise ValueError("请指定一个已导出的 ZIP 轨迹文件")
    if source.stat().st_size > LIMIT:
        raise ValueError("轨迹文件超过 96 MiB")
    try:
        with zipfile.ZipFile(source, "r") as bundle:
            frames = _members(bundle)
            view = RunView.model_validate_json(bundle.read("run.json"))
            steps = []
            with bundle.open("trace.jsonl") as lines:
                for index, line in enumerate(lines, 1):
                    if index > view.request.budget.steps:
                        raise ValueError("轨迹超过任务步数上限")
                    step = Step.model_validate_json(line)
                    if step.index != index:
                        raise ValueError(f"第 {index} 步编号不连续")
                    _attach(bundle, step, frames, view.request.record)
                    steps.append(step)
            if frames:
                raise ValueError("轨迹包中有未关联的截图")
            _validate(view, steps)
            return view, steps
    except ValidationError:
        raise ValueError("任务或步骤的 JSON 格式与当前版本不符") from None
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError):
        raise ValueError("无法读取 ZIP 轨迹包，请确认文件完整") from None
