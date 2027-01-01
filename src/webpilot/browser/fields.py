"""Keep two visible-field readings private to the verifier, separate from planner input."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from webpilot.models import (
    CLARIFY_COLUMNS,
    Check,
    FieldClarification,
    FieldEvidence,
    FieldQuery,
    Observation,
)

UNAVAILABLE = {
    "busy": "页面仍在更新或有对话框，无法确认目标字段",
    "limit": "表格或列表超过核验上限，无法排除其他匹配",
    "unsupported": "当前页面的字段结构不支持独立核验",
    "obscured": "字段、行名或表头未完整显示，无法确认对应关系",
    "missing": "未找到指定字段或匹配行",
    "ambiguous": "存在多个匹配的字段或行，无法确定唯一答案",
}


def unsure(reason: str) -> Check:
    return Check(passed=False, independent=False, detail=reason)


@dataclass(slots=True)
class FieldProbe:
    query: FieldQuery
    observation: Observation | None = None
    sample: dict[str, Any] | None = None

    def parameters(self) -> dict[str, Any]:
        args = self.query.model_dump(mode="json")
        if 1 <= len(self.query.conditions) < 4:
            args["clarifiers"] = sorted(CLARIFY_COLUMNS)
        return args

    def check(self, obs: Observation, fresh: FieldProbe, answer: str) -> Check:
        # Never include the observed answer (or another cell) in replan feedback.
        if self.observation is not obs or not self.sample or not fresh.observation:
            return unsure("没有与本次观察对应的字段证据")
        if (
            self.query != fresh.query
            or fresh.observation.page_key != obs.page_key
            or fresh.observation.tabs != obs.tabs
            or self.sample != fresh.sample
        ):
            return unsure("观察与复核时的字段、位置或页面已变化")
        data = self.sample
        if data["status"] == "ambiguous" and data.get("suggest"):
            try:
                prompt = FieldClarification.model_validate(data["suggest"])
            except ValidationError:
                return unsure(UNAVAILABLE["ambiguous"])
            if not prompt.applies_to(self.query):
                return unsure(UNAVAILABLE["ambiguous"])
            return Check(
                passed=False,
                independent=False,
                detail=UNAVAILABLE["ambiguous"],
                field_clarification=prompt,
            )
        if data["status"] != "found":
            return unsure(UNAVAILABLE[data["status"]])
        if " ".join(answer.split()) != data["value"]:
            return Check(passed=False, detail="回答与所选字段不一致，请核对行和列，只返回字段原文")
        proof = FieldEvidence(
            name=self.query.name,
            where=self.query.where,
            source=data["source"],
            block=data["block"],
            row=data["row"],
            column=data["column"],
        )
        if proof.source == "definition":
            location = f"第 {proof.block} 个定义列表的第 {proof.row} 项"
        else:
            location = f"第 {proof.block} 张表第 {proof.row} 行第 {proof.column} 列（含表头）"
        return Check(
            passed=True,
            detail="两次读取一致，答案匹配" + location,
            field_evidence=proof,
            evidence=[obs.url],
        )
