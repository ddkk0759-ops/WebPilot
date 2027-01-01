"""Replay documented fill/click actions on freshly reset local MiniWoB++ pages."""

from __future__ import annotations

import argparse
import asyncio
import re
from pathlib import Path

from form_results import ROOT, Split, compare, won
from pydantic import Field

from webpilot.eval.gym import GymEnv, check_gym
from webpilot.eval.miniwob import CATALOG_SHA256, TASKS, fixture_digest
from webpilot.eval.report import TraceEntry, Trial
from webpilot.models import Action, Decision, Mode, Observation, Schema, Tool


class Target(Schema):
    number: int = Field(ge=1, le=10)
    label: str
    source: str


class Scene(Schema):
    """Reconstructed public UI, separate from the live model's original trace."""

    seed: int
    task: str
    rows: list[tuple[str, str]]
    targets: list[Target]
    button: int
    before: list[list[str]]
    reward: int | None = Field(ge=0, le=1)

    def locator(self, step: TraceEntry) -> Action:
        if step.tool == "click" and step.element == "Submit":
            return Action(tool=Tool.CLICK, target=self.button)
        if step.tool == "fill" and step.outcome == "gym_action":
            # Recheck the rejected attempt, never redirect it to a valid input.
            if step.element == "Submit":
                return Action(tool=Tool.FILL, target=self.button, value=step.value)
            if re.fullmatch(r"[1-9][0-9]{0,4}", step.element) and int(step.element) not in {
                self.button,
                *(t.number for t in self.targets),
            }:
                return Action(tool=Tool.FILL, target=int(step.element), value=step.value)
        if step.tool == "fill" and (match := re.fullmatch(r"\[(\d+)] (.+)", step.element)):
            number = int(match[1])
            for target in self.targets:
                if target.number == number and target.source == match[2]:
                    return Action(tool=Tool.FILL, target=number, value=step.value)
        raise ValueError(f"记录中没有可复现的填框或提交动作 {self.task}/{self.seed}/{step.index}")


def target_label(goal: str) -> str:
    match = re.fullmatch(r"Enter the value of (.+) into the text field and press Submit\.", goal)
    if not match:
        raise ValueError("单框目标与环境格式不一致")
    return match[1]


def visible_scene(row: Trial, obs: Observation) -> Scene:
    pairs = [line.split("\t") for line in obs.text.splitlines() if "\t" in line]
    if not pairs or any(len(pair) != 2 for pair in pairs):
        raise ValueError("没有完整的公开表格行")
    edits = [el for el in obs.elements if el.role == "textbox"]
    (button,) = [el.id for el in obs.elements if el.name == "Submit" and el.role == "button"]
    targets = []
    for field in edits:
        label = target_label(row.result.goal) if row.case == "read-table" else field.name
        source = field.name or "无标签文本框"
        if field.context:
            source += f"（{field.context}）"
        targets.append(Target(number=field.id, label=label, source=source))
    return Scene(
        seed=row.seed,
        task=row.case,
        rows=[(k, v) for k, v in pairs],
        targets=targets,
        button=button,
        before=[],
        reward=None,
    )


def verify_scene(row: Trial, scene: Scene) -> None:
    """Also check the before-action snapshots without a browser or model."""
    names = [target.label for target in scene.targets]
    numbers = [target.number for target in scene.targets]
    single = row.case == "read-table"
    sources = ["无标签文本框" if single else f"{label}（按同排相邻标签推断）" for label in names]
    if (
        (row.seed, row.case) != (scene.seed, scene.task)
        or len(scene.rows) != 5
        or any(not k.strip() or not v.strip() for k, v in scene.rows)
        or len(dict(scene.rows)) != len(scene.rows)
        or numbers != ([1] if single else [1, 2])
        or [t.source for t in scene.targets] != sources
        or len(names) != len(set(names))
        or not set(names).issubset(dict(scene.rows))
        or scene.button != len(names) + 1
        or (single and names[0] != target_label(row.result.goal))
        or len(scene.before) != len(row.trace)
    ):
        raise ValueError(f"公开表格或目标与原任务不一致 {row.key}")
    expected = [""] * len(names)
    for state, step in zip(scene.before, row.trace, strict=True):
        if state != expected:
            raise ValueError(f"操作前输入与前一步不一致 {row.key} {step.index}")
        action = scene.locator(step)
        if step.outcome in {"loop", "precondition", "gym_action"}:
            continue
        if action.tool == Tool.FILL and step.outcome == "ok":
            expected[numbers.index(int(action.target or 0))] = action.value
        elif action.tool != Tool.CLICK or step.outcome not in {"reward", "no_reward"}:
            raise ValueError(f"无法复算的动作 {row.key} {step.index}")
    final = row.result.check
    reward = int(won(row)) if final is not None else None
    if scene.reward != reward:
        raise ValueError(f"复现奖励不符 {row.key}")
    if final is not None and ([dict(scene.rows)[k] for k in names] == expected) != won(row):
        raise ValueError(f"公开行与提交内容无法解释奖励 {row.key}")


async def replay(row: Trial) -> Scene:
    env = GymEnv(row.case, row.seed, Mode.AUTO, False)
    try:
        async with asyncio.timeout(120):
            goal = await env.start()
            if goal != row.result.goal:
                raise ValueError(f"重置后的目标不同 {row.key}")
            scene: Scene | None = None
            for step in row.trace:
                obs = await env.observe(goal)
                current = visible_scene(row, obs)
                if scene is None:
                    scene = current
                elif scene.model_copy(update={"before": []}) != current:
                    raise ValueError(f"表格或控件已改变 {row.key}")
                scene.before.append([e.value for e in obs.elements if e.role == "textbox"])
                action = scene.locator(step)
                if step.outcome in {"precondition", "loop"}:
                    continue  # No action was sent in the original run.
                outcome = await env.act(Decision(action=action, intent="复查已记录动作"), obs)
                if outcome.ok == (step.outcome == "gym_action"):
                    raise ValueError(f"动作执行结果不同 {row.key} {step.index}")
                if (end := env.terminal()) is not None:
                    if end != row.result.check or step.index != len(row.trace):
                        raise ValueError(f"终止位置或独立奖励不同 {row.key}")
                    scene.reward = int(end.passed)
            if scene is None:
                raise ValueError(f"没有可供检查的步骤 {row.key}")
            verify_scene(row, scene)
            return scene
    finally:
        await env.close()


def load(rows: list[Trial], path: Path, *, partial: bool = False) -> list[Scene]:
    scenes = [Scene.model_validate_json(line) for line in path.read_bytes().splitlines()]
    if len(scenes) > len(rows) or (not partial and len(scenes) != len(rows)):
        raise ValueError("复查记录条数与原版次不符")
    for row, scene in zip(rows[: len(scenes)], scenes, strict=True):
        verify_scene(row, scene)
    return scenes


def capture(rows: list[Trial], path: Path, resume: bool) -> None:
    if fixture_digest(check_gym(TASKS), TASKS) != CATALOG_SHA256:
        raise ValueError("仅能使用与记录一致的本地 MiniWoB++ 版本")
    count = len(load(rows, path, partial=True)) if resume else 0
    if resume and count and not path.read_bytes().endswith(b"\n"):
        raise ValueError("末行缺少换行，已停止追加")
    with asyncio.Runner() as runner, path.open("a" if resume else "x", encoding="utf-8") as output:
        for row in rows[count:]:
            scene = runner.run(replay(row))
            output.write(scene.model_dump_json() + "\n")
            output.flush()
            print(row.seed, row.case, len(scene.before), scene.reward, flush=True)
    load(rows, path)


def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--dev", action="store_true")
    cli.add_argument("--labels", action="store_true", help="开发组追加的仅标签对照")
    cli.add_argument("--capture", type=Path, help="启动 BrowserGym 重放动作，写入新文件")
    cli.add_argument("--resume", action="store_true", help="只追加已校验记录的缺失后缀")
    args = cli.parse_args()
    if (args.labels and not args.dev) or (args.resume and not args.capture):
        cli.error("标签对照仅限 --dev，续跑需要 --capture")
    split: Split = "dev" if args.dev else "holdout"
    version = "labels" if args.labels else "paired"
    rows = compare(split)[version].trials
    if args.capture:
        capture(rows, args.capture, args.resume)
    else:
        scenes = load(rows, ROOT / f"{version}-{split}.jsonl")
        print(
            f"核对 {len(scenes)} 份表单复查记录，{sum(len(s.before) for s in scenes)} 次动作前状态"
        )


if __name__ == "__main__":
    main()
