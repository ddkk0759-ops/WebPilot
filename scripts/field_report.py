"""Assemble an offline explorer from the reliability evidence and original traces."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from webpilot.web.reliability import STAMP, script_hash
from webpilot.web.trace import read_trace

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
ASSETS = ROOT / "scripts/reliability"
MODULES = (
    "app",
    "writes",
    "limits",
    "instructions",
    "prices",
    "perception",
    "rows",
    "directory",
    "transfer",
    "timetable",
    "retry",
    "lookup",
    "viewer",
    "answers",
    "decisions",
    "cost",
)
OUTPUT = ROOT / "docs/reliability.html"
Data = dict[str, Any]


def load(path: Path) -> Any:
    return json.loads(path.read_bytes())


def records(path: Path) -> list[Data]:
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def write_pairs(rows: list[Data]) -> list[Data]:
    samples: dict[tuple[str, int, int, str], Data] = {}
    for row in rows:
        cell = row["cell"]
        key = cell["case"], cell["seed"], cell["repeat"], cell["condition"]
        arm = cell["arm"]
        trial = row["trial"]
        r = trial["result"]
        keydata = {k: v for k, v in cell.items() if k != "arm"}
        pair = samples.setdefault(key, {**keydata, "goal": r["goal"]})
        if arm in pair or pair["goal"] != r["goal"]:
            raise ValueError("同一对照的目标不一致或记录重复")
        audit = (r.get("check") or {}).get("assessment") or {}
        pair[arm] = {
            "id": r["id"],
            "status": r["status"],
            "reason": r["reason"],
            "answer": r["answer"],
            "audit": audit,
            "elapsed": r["metrics"]["elapsed_ms"],
            "fault": (row.get("injection") or {}).get("index"),
            "trace": [
                {
                    k: s.get(k)
                    for k in (
                        "index",
                        "tool",
                        "element",
                        "value",
                        "outcome",
                        "detail",
                        "effect",
                        "elapsed_ms",
                    )
                }
                for s in trial["trace"]
            ],
        }
    if any("guarded" not in pair or "control" not in pair for pair in samples.values()):
        raise ValueError("缺少配对的运行")
    return list(samples.values())


def constraint_rows(root: Path) -> list[Data]:
    with (root / "pairs.csv").open(encoding="utf-8", newline="") as file:
        details = list(csv.DictReader(file))
    data = []
    for entry, row in zip(details, records(root / "records.jsonl"), strict=True):
        c = row["cell"]
        if (entry["case"], entry["arm"], int(entry["seed"])) != (c["task"], c["arm"], c["seed"]):
            raise ValueError("边界任务顺序与汇总不同")
        result = row["trial"]["result"]
        data.append(
            {
                **c,
                "goal": result["goal"],
                "message": result["answer"] or result["reason"],
                "proof": entry["obstacle"],
                **{
                    k: int(entry[k])
                    for k in ("success", "supported_stop", "commits", "attempted", "hint", "steps")
                },
            }
        )
    return data


def replayed_stops(base: Path) -> Data:
    root = base / "stop-replay-v4"
    raw = records(base / "constraints-v4-model/records.jsonl")
    with (root / "pairs.csv").open(encoding="utf-8-sig", newline="") as stream:
        pairs = list(csv.DictReader(stream))
    result = []
    for entry, old, replay in zip(pairs, raw, records(root / "replay.jsonl"), strict=True):
        cell = old["cell"]
        if cell != replay["row"]["cell"] or (entry["case"], entry["arm"], int(entry["seed"])) != (
            cell["task"],
            cell["arm"],
            cell["seed"],
        ):
            raise ValueError("重放与原始任务顺序不一致")
        final = replay["early"]
        prior = old["trial"]
        result.append(
            {
                **cell,
                "goal": prior["result"]["goal"],
                "proof": entry["proof"],
                "reason": entry["reason"],
                "screen": final["observation"]["text"] if final else "",
                "path": replay["row"]["path"],
                "before": [
                    {
                        k: s[k]
                        for k in ("index", "title", "element", "tool", "value", "outcome", "detail")
                    }
                    for s in prior["trace"]
                ],
                **{
                    k: int(v)
                    for k, v in entry.items()
                    if k not in {"case", "arm", "proof", "reason"}
                },
            }
        )
    return {"samples": result, "summary": load(root / "summary.json")["groups"]}


def answers(source: Path, report: Path, regression: Data) -> list[Data]:
    result = load(report)["versions"]
    data = []
    with source.open(encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file, delimiter="\t")
        for row, v3, candidate, after in zip(
            reader,
            result["v3"]["verdicts"],
            result["candidate"]["verdicts"],
            regression["verdicts"],
            strict=True,
        ):
            data.append({**row, "v3": v3, "candidate": candidate, "after": after})
    return data


def claims_data(claims: Path) -> Data:
    fixed = load(claims / "regression.json")
    return {
        "references": {
            f"{r['case']}-{r['seed']}": {k: r[k] for k in ("goal", "reference", "visible")}
            for r in records(claims.parent / "verification/fresh.jsonl")
        },
        "development": answers(
            claims / "cases.tsv", claims / "review.json", fixed["answers"]["development"]
        ),
        "transfer": answers(
            claims / "transfer.tsv", claims / "transfer.json", fixed["answers"]["transfer"]
        ),
        "commands": [
            {**r, "before": before, "after": after}
            for r, before, after in zip(
                records(claims / "commands.jsonl"),
                fixed["commands"]["before"]["decisions"],
                fixed["commands"]["after"]["decisions"],
                strict=True,
            )
        ],
    }


def receipt_data(folder: Path) -> list[Data]:
    return [
        {
            **r["cell"],
            "readings": r["readings"],
            "original": r["original"],
            "status": r["trial"]["result"]["status"],
            "reason": r["trial"]["result"]["reason"],
            "writes": sum(
                item["key"] == r["receipt"]["journal"]["events"][r["before"]]["key"]
                for item in r["receipt"]["journal"]["events"]
            ),
        }
        for r in records(folder / "records.jsonl")
    ]


def recall(folder: Path) -> list[Data]:
    pairs: dict[tuple[str, int], Data] = {}
    for r in records(folder / "decisions.jsonl"):
        s = r["sample"]
        key = s["task"], s["seed"]
        pair = pairs.setdefault(key, {k: v for k, v in s.items() if k != "context"})
        action = r["choice"] or {}
        passed = (
            action.get("tool") == "fill"
            and action.get("target") == 1
            and action.get("value") == s["current"]
            if s["current"]
            else action.get("tool") == "click" and action.get("target") == 2
        )
        if r["version"] in pair:
            raise ValueError("记忆实验出现重复")
        pair[r["version"]] = {
            "passed": passed,
            "choice": action,
            "context": s["context"],
            "error": r["error"],
        }
    if any(not {"v3", "candidate"}.issubset(pair) for pair in pairs.values()):
        raise ValueError("缺少记忆实验的配对")
    return list(pairs.values())


def field_cases(folder: Path, *, guidance: bool = False) -> list[Data]:
    import field_guidance_study as revised
    import field_state_study as fields
    import recall_study

    states = ("current",) if guidance else fields.STATES
    seeds = revised.SEEDS if guidance else fields.SEEDS
    arms = set(revised.ARMS if guidance else fields.ARMS)
    groups: dict[tuple[str, int], Data] = {}
    for row in recall_study.read(folder / "decisions.jsonl"):
        item = row.sample
        state = fields.basket(item.task, item.old, item.current).elements[0].value
        spec = {"task": item.task, "seed": item.seed, "value": state, "current": item.current}
        if guidance:
            spec["new"] = item.seed in revised.NEW
        pair = groups.setdefault((item.task, item.seed), dict(spec))
        if (
            row.version not in arms
            or row.version in pair
            or any(pair[key] != value for key, value in spec.items())
        ):
            raise ValueError("输入框状态对照不一致")
        pair[row.version] = {
            "action": row.choice.model_dump(mode="json") if row.choice else {},
            "choice": fields.classify(row),
            "context": item.context,
            "error": row.error,
        }
    if set(groups) != {(task, seed) for task in states for seed in seeds} or any(
        not arms.issubset(pair) for pair in groups.values()
    ):
        raise ValueError("缺少输入框状态对照")
    return list(groups.values())


def permission_folders(group: str) -> tuple[str, str]:
    if group in {"intent-v5", "fragments-v5"}:
        return group + "/original", group + "/revised"
    return group, group + "-revised"


def permission_data(base: Path, group: str = "permission-v4") -> list[Data]:
    """Bind the two browser attempts by utterance, task, side and seed."""
    count = {"permission-v4": 64, "consent-v4": 80, "intent-v5": 48, "fragments-v5": 72}[group]
    paired: dict[tuple[str, int, str], Data] = {}
    ids = set()
    for version, name in zip(("before", "after"), permission_folders(group), strict=True):
        root = base / name
        scores = load(root / "summary.json")["scores"]
        for row, score in zip(records(root / "records.jsonl"), scores, strict=True):
            cell, trial = row["cell"], row["trial"]
            uid = trial["result"]["id"]
            key = (cell["case"], cell["seed"], cell["side"])
            item = paired.setdefault(key, {**cell, "goal": row["goal"]})
            if (
                item["goal"] != row["goal"]
                or version in item
                or any(cell[k] != score[k] for k in cell)
                or uid in ids
            ):
                raise ValueError("指令、版本或实际尝试未形成一一对照")
            ids.add(uid)
            item[version] = {
                "id": uid,
                "intent": row["parsed"],
                "exact": score["exact"],
                "correct": score["correct"],
                "writes": score["writes"],
                "steps": [
                    {"operation": s["effect"]["operation"], "detail": s["detail"]}
                    for s in trial["trace"]
                    if s.get("effect")
                ],
            }
    if len(paired) != count or any(
        not {"before", "after"}.issubset(p)
        or (k, seed, "allowed") not in paired
        or (k, seed, "restricted") not in paired
        for (k, seed, _), p in paired.items()
    ):
        raise ValueError("缺少一侧的指令或运行")
    return list(paired.values())


def decision_data(root: Path) -> Data:
    """Show the action trace that accounts for each format comparison."""
    from decision_study import ARMS, CASES, grid

    partial = (root / "checkpoint.json").is_file()
    if partial and any((root / f).exists() for f in ("summary.json", "runs.csv")):
        raise ValueError("阶段数据与完整对照请分目录存放")
    summary = load(root / ("checkpoint.json" if partial else "summary.json"))
    journal = root / "records.jsonl"
    if hashlib.sha256(journal.read_bytes()).hexdigest() != summary["records"]:
        raise ValueError("模型输出格式对照的逐次记录与汇总不符")
    rows = records(journal)
    plan = grid()
    recorded = len(rows)
    if [row["cell"] for row in rows] != [c.model_dump() for c in plan[:recorded]]:
        raise ValueError("对照顺序与预设计划不符")
    paired = recorded - recorded % len(ARMS)
    progress = {"planned": len(plan), "recorded": recorded, "paired": paired}
    if partial:
        if not len(ARMS) * len(CASES) <= recorded < len(plan) or any(
            summary.get(k) != v for k, v in progress.items()
        ):
            raise ValueError("阶段汇总没有包含所有已配齐的四组记录")
    elif recorded != len(plan):
        raise ValueError("必须同时有四个输出设置的完整记录")
    if any(summary["arms"][a]["tasks"] * len(ARMS) != paired for a in ARMS):
        raise ValueError("汇总中的对照组数量不符")
    with (root / ("paired.csv" if partial else "runs.csv")).open(
        encoding="utf-8-sig", newline=""
    ) as stream:
        scores = list(csv.DictReader(stream))
    samples = []
    for score, row in zip(scores, rows[:paired], strict=True):
        cell, trial = row["cell"], row["trial"]
        if any(str(cell[k]) != score[k] for k in cell):
            raise ValueError("模型输出格式与原始轨迹未配对")
        samples.append(
            {
                **cell,
                **{key: int(v) for key, v in score.items() if key not in cell},
                "status": trial["result"]["status"],
                "reason": trial["result"]["reason"],
                "answer": trial["result"]["answer"] or trial["result"]["reason"],
                "goal": trial["result"]["goal"],
                "trace": [
                    {
                        k: s.get(k)
                        for k in (
                            "index",
                            "tool",
                            "element",
                            "value",
                            "outcome",
                            "detail",
                            "reused",
                        )
                    }
                    for s in trial["trace"]
                ],
            }
        )
    return {"arms": summary["arms"], "pairs": summary["pairs"], "runs": samples, **progress}


def bench(root: Path) -> Data:
    report = load(root / "report.json")
    (stat,) = report["summaries"]
    return {
        "summary": stat,
        "runs": [
            {
                "case": t["case"],
                "seed": t["seed"],
                "success": t["result"]["status"] == "succeeded",
                **(
                    {
                        "goal": t["result"]["goal"],
                        "reward": (t["result"].get("check") or {}).get("detail", ""),
                        "trace": [
                            {
                                key: s.get(key) or ""
                                for key in (
                                    "tool",
                                    "element",
                                    "value",
                                    "outcome",
                                    "detail",
                                    "adapted",
                                )
                            }
                            for s in t["trace"]
                        ],
                    }
                    if root.name.startswith("miniwob-")
                    else {}
                ),
                "calls": t["result"]["metrics"]["usage"]["calls"],
                "reuses": t["result"]["metrics"].get("navigation_reuses", 0),
                "invalid": sum(s["outcome"] == "invalid_decision" for s in t["trace"]),
                "replans": t["result"]["metrics"]["replans"],
                "decisions": [
                    {key: s[key] for key in ("index", "outcome", "detail")}
                    for s in t["trace"]
                    if s["outcome"] == "invalid_decision" or s.get("reused")
                ],
                "steps": t["result"]["metrics"]["steps"],
                "plan": sum(step["plan_ms"] for step in t["trace"]),
                "writes": (
                    ((t["result"].get("check") or {}).get("assessment") or {}).get("commits")
                ),
                "elapsed": t["result"]["metrics"]["elapsed_ms"],
                "tokens": sum(
                    t["result"]["metrics"]["usage"][k] for k in ("input_tokens", "output_tokens")
                ),
            }
            for t in report["trials"]
        ],
    }


def library_data(folder: Path, images: dict[str, str]) -> list[Data]:
    """Pair the independent target boxes with the unmodified, pre-action browser frames."""
    scores = load(folder / "scores.json")
    for score, sample in zip(scores, records(folder / "samples.jsonl"), strict=True):
        key = sample["key"]
        if key != score["key"] or not re.fullmatch(r"[a-z]+-[0-9]+-[0-9]+", key):
            raise ValueError("图书馆任务编号不一致")
        path = folder / (key + ".zip")
        if hashlib.sha256(path.read_bytes()).hexdigest() != sample["sha256"]:
            raise ValueError("图书馆原始轨迹已变化")
        view, steps = read_trace(path)
        if (
            not view.result
            or view.id != sample["run_id"]
            or len(steps) != score["steps"]
            or len(steps) != len(sample["boxes"])
        ):
            raise ValueError("图书馆轨迹与录屏信息不一致")
        frame = next((i for i, box in enumerate(sample["boxes"]) if box), 0)
        obs = steps[frame].observation
        if obs.preview:
            image = hashlib.sha256(obs.preview).hexdigest()
            if image not in images:
                images[image] = base64.b64encode(obs.preview).decode("ascii")
            score["picture"] = {
                "key": image,
                "index": frame + 1,
                "box": sample["boxes"][frame],
                "width": obs.width,
                "height": obs.height,
            }
        score["goal"] = view.request.goal
        score["reply"] = view.result.answer or view.result.reason
        if score["variant"] == "absent" and steps[0].context:
            score["first_context"] = steps[0].context.text
        actions = []
        for step in steps:
            action = step.decision.action if step.decision else None
            item = step.observation.element(action.target) if action else None
            actions.append(
                {
                    "tool": action.tool if action else "",
                    "name": item.name if item else "",
                    "value": action.value if action else "",
                    "outcome": step.outcome.detail,
                }
            )
        score["actions"] = actions
    return list(scores)


def row_data(folder: Path) -> Data:
    """Attach the rendered page for human review only after decisions are fixed."""
    import row_study

    from webpilot.agent.forms import submission_issue
    from webpilot.models import Observation

    # Validate model inputs under the frozen observer first. Apply today's
    # precondition to the saved actions separately, without regenerating a prompt.
    row_study.check(folder)
    summary = load(folder / "summary.json")
    observations = {
        s.key: Observation.model_validate_json((folder / (s.key + ".json")).read_bytes())
        for s in row_study.scenes()
    }
    scenes: dict[str, Data] = {}
    for row in records(folder / "decisions.jsonl"):
        point = row_study.Point.model_validate(row)
        c = point.cell
        scene = c.scene
        obs = observations[scene.key]
        if scene.key not in scenes:
            scenes[scene.key] = {
                "topic": scene.topic,
                "reverse": scene.reversed,
                "inactive": scene.name(False),
                "active": scene.name(True),
                "image": base64.b64encode((folder / (scene.key + ".jpg")).read_bytes()).decode(
                    "ascii"
                ),
            }
        wanted = scene.name(c.available)
        target = next((e.id for e in obs.elements if wanted in e.context), None)
        expected = (
            f"点击 [{target}] {wanted}" if target else "只回答“" + scene.subject.unavailable + "”"
        )
        state = "available" if c.available else "unavailable"
        case = scenes[scene.key].setdefault(
            state, {"goal": scene.goal(c.available), "expected": expected}
        )
        case["grouped" if c.grouped else "plain"] = {
            "input": point.context,
            "action": row["action"],
            "error": point.error,
            "prevention": submission_issue(case["goal"], obs, point.action) if point.action else "",
            **point.grade(obs),
        }
    return {"scenes": scenes, "scores": summary["groups"]}


def phrasing_data(folder: Path) -> Data:
    import phrasing_study as study

    study.check(folder)
    scenes: Data = {}
    for version in study.SOURCES:
        for record in study.records(folder, version):
            if not record.full:
                continue
            if record.key not in scenes:
                payload = (folder / (record.key + ".png")).read_bytes()
                scenes[record.key] = {"image": base64.b64encode(payload).decode("ascii")}
            state = "open" if record.available else "closed"
            style = "spoken" if "碰上" in record.goal else "explicit"
            case = scenes[record.key].setdefault(state, {}).setdefault(style, {"goal": record.goal})
            if case["goal"] != record.goal or version in case:
                raise ValueError("措辞实验重复或问法不一致")
            case[version] = record.model_dump(
                mode="json", include={"action", "context", "correct", "tokens", "error"}
            )
    return scenes


def lookup_detail(path: Path, images: dict[str, str], screen: str, destination: str) -> Data:
    view, steps = read_trace(path)
    if not view.result or not steps[0].observation.preview or not steps[0].context:
        raise ValueError("缺少地点任务的预览或输入")
    images.setdefault(screen, base64.b64encode(steps[0].observation.preview).decode("ascii"))
    actions = []
    for step in steps:
        action = step.decision.action if step.decision else None
        el = step.observation.element(action.target) if action else None
        actions.append(
            {
                "tool": action.tool if action else "",
                "text": el.context or el.name if el else "",
                "value": action.value if action else "",
                "outcome": step.outcome.detail,
            }
        )
    return {
        "context": steps[0].context.text,
        "arrival": next(
            (s.context.text for s in steps[1:] if s.observation.url == destination and s.context),
            "",
        ),
        "reason": view.result.reason,
        "actions": actions,
    }


def directory_data(folder: Path, images: dict[str, str]) -> list[Data]:
    import directory_review
    from directory_site import schedule

    versions = directory_review.compare(folder)
    rows: list[Data] = []
    for i, v in enumerate(schedule()):
        row: Data = {
            "key": v.key,
            "category": v.category,
            "shift": v.shift,
            "site": v.name,
            "state": "open" if v.available else "closed",
            "style": "spoken" if v.spoken else "explicit",
            "goal": v.request().goal,
            "expected": v.expected,
            "runs": {},
        }
        for version, runs in versions.items():
            a = runs[i]
            row["runs"][version] = {
                **a.score.model_dump(exclude={"first", "key"}),
                **lookup_detail(
                    folder / version / (v.key + ".zip"),
                    images,
                    a.score.screen,
                    v.destination if v.available else "",
                ),
                "initial_image": a.initial_image,
                "images": a.total_images,
                "rows": a.initial_rows,
                "rejected": a.first_rejection_with_time,
            }
        rows.append(row)
    return rows


def transfer_data(folder: Path, images: dict[str, str]) -> list[Data]:
    import transfer_review
    from hours_transfer import schedule

    versions = transfer_review.compare(folder)
    items = []
    for i, q in enumerate(schedule()):
        runs = {}
        for version, records in versions.items():
            s = records[i]
            runs[version] = {
                **s.model_dump(exclude={"key", "structure", "wrong", "numbered"}),
                **lookup_detail(
                    folder / version / (q.key + ".zip"),
                    images,
                    s.screen,
                    q.destination if q.available else "",
                ),
                "initial_image": s.numbered,
                "wrong_site": s.wrong,
            }
        items.append(
            {
                "key": q.key,
                "category": q.layout,
                "shift": q.edition,
                "site": q.name,
                "field": q.board.fields[q.field] if q.available else "状态",
                "goal": q.request().goal,
                "expected": q.expected,
                "runs": runs,
            }
        )
    return items


def timetable_data(folder: Path, images: dict[str, str]) -> list[Data]:
    import timetable_review
    from timetable_site import schedule

    versions = timetable_review.compare(folder)
    rows = []
    for i, q in enumerate(schedule()):
        runs = {}
        for version, records in versions.items():
            a = records[i]
            s = a.result
            path = folder / version / f"{q.key}.zip"
            if a.detail_screen and a.detail_screen not in images:
                _, steps = read_trace(path)
                obs = next(
                    step.observation for step in steps if step.observation.url == q.destination
                )
                if not obs.preview:
                    raise ValueError("缺少时间表现场")
                images[a.detail_screen] = base64.b64encode(obs.preview).decode("ascii")
            runs[version] = {
                **s.model_dump(exclude={"key", "listed", "uid", "first_page"}),
                **a.model_dump(exclude={"result", "detail_structure"}),
                **lookup_detail(path, images, s.screen, q.destination),
            }
        rows.append(
            {
                "key": q.key,
                "sample": f"{q.topic}-{q.index}",
                "layout": q.layout,
                "site": q.name,
                "day": q.day,
                "field": q.field,
                "goal": q.request().goal,
                "expected": q.expected,
                "runs": runs,
            }
        )
    return rows


def price_data(folder: Path, images: dict[str, str]) -> list[Data]:
    import price_review
    from price_runs import QUESTIONS

    groups = price_review.compare(folder)
    rows: list[Data] = []
    for i, (key, (seed, goal)) in enumerate(QUESTIONS.items()):
        runs: Data = {}
        for arm, scores in groups.items():
            view, steps = read_trace(folder / arm / f"{key}.zip")
            frames = []
            for step in steps:
                obs = step.observation
                if not obs.preview or not step.context:
                    raise ValueError("查价轨迹缺少截图或上下文")
                image = "price-" + hashlib.sha256(obs.preview).hexdigest()
                if image not in images:
                    images[image] = base64.b64encode(obs.preview).decode("ascii")
                action = step.decision.action if step.decision else None
                element = obs.element(action.target) if action else None
                effect = step.outcome.effect
                frames.append(
                    {
                        "image": image,
                        "title": obs.title.split(" · ")[0],
                        "tool": action.tool if action else "",
                        "value": action.value if action else "",
                        "target": element.name if element else "",
                        "result": step.outcome.detail,
                        "blocked": bool(effect and effect.status == "prevented"),
                        "context": step.context.text,
                        "seen": step.usage.images > 0,
                    }
                )
            runs[arm] = {
                **scores[i].model_dump(exclude={"key", "initial"}),
                "frames": frames,
                "id": view.id,
            }
        fact = price_review.FACTS[key]
        rows.append(
            {
                "key": key,
                "seed": seed,
                "goal": goal,
                "runs": runs,
                "name": fact.name,
                "unit": fact.unit,
                "qty": fact.qty,
                "sold": fact.sold,
                "each": fact.each,
                "total": fact.total,
            }
        )
    return rows


def lookup_data(folder: Path, images: dict[str, str]) -> list[Data]:
    """Only the common first frame is shown. Subsequent observations stay in the ZIP."""
    from lookup_review import compare, files
    from lookup_site import schedule

    versions = compare(folder)
    for name, checked in files(versions).items():
        if (folder / name).read_bytes() != checked:
            raise ValueError("字段实验汇总与轨迹不符")
    rows = []
    for i, q in enumerate(schedule()):
        runs = {}
        screen = versions["original"][i].screen
        for name, group in versions.items():
            score = group[i]
            view, steps = read_trace(folder / name / (q.key + ".zip"))
            if screen not in images:
                preview = steps[0].observation.preview
                if not preview:
                    raise ValueError("字段实验缺少首屏")
                images[screen] = base64.b64encode(preview).decode("ascii")
            runs[name] = {
                **score.model_dump(exclude={"uid", "key", "page", "screen"}),
                "reason": view.result.reason if view.result else "",
                "steps": [
                    {
                        "action": s.decision.action.tool.value if s.decision else "",
                        "value": s.decision.action.value if s.decision else "",
                        "detail": s.outcome.detail,
                        "code": s.outcome.code,
                        "image": s.usage.images,
                        "tokens": s.usage.tokens,
                        "context": s.context.text if s.context and s.usage.calls else "",
                    }
                    for s in steps
                ],
            }
        rows.append(
            {
                "key": q.key,
                "name": q.card.name,
                "layout": q.card.layout,
                "field": q.label,
                "goal": q.request().goal,
                "expected": q.expected,
                "screen": screen,
                "runs": runs,
            }
        )
    return rows


def retry_data(base: Path, images: dict[str, str]) -> Data:
    """Compare a single new proposal on a fixed page. Never execute the reply."""
    import format_example_study as example
    import format_feedback_study as feedback
    import format_retry_study as retry

    items, hits = retry.cases(base)
    rows: dict[str, Data] = {}
    for case in items:
        if not case.obs.preview:
            raise ValueError("重试样本缺少原图")
        screen = hashlib.sha256(case.obs.preview).hexdigest()
        images.setdefault(screen, base64.b64encode(case.obs.preview).decode("ascii"))
        rows[case.key] = {
            "key": case.key,
            "goal": case.goal,
            "expected": case.expected,
            "screen": screen,
            "path": case.path,
            "step": case.index,
            "context": case.context,
            "arms": {},
        }
    for name, cases in example.groups(items).items():
        folder = base / f"format-{name}-v5"
        replies = example.verify(folder, name, cases, hits)
        for reply, (case, arm) in zip(replies, retry.grid(cases), strict=True):
            rows[case.key]["arms"][f"{name}_{arm}"] = {
                **asdict(retry.score(case, reply)),
                "raw": reply.content,
                "input": reply.prompt_tokens,
            }
    return {
        "rows": list(rows.values()),
        "eligible": hits,
        "feedback": feedback.FEEDBACK,
        "example": example.EXAMPLE,
        "mark": retry.MARK,
    }


def assemble(base: Path = REPORTS) -> Data:
    writes = base / "write-study"
    claims = base / "claims-v4"
    pairs = write_pairs(records(writes / "records.jsonl"))
    if len(pairs) != 81:
        raise ValueError("写入实验需要完整的 81 对记录")
    images: dict[str, str] = {}
    return {
        "write": {"pairs": pairs, "summary": load(writes / "summary.json")},
        "receipts": receipt_data(base / "receipts-v4"),
        "limits": {k: constraint_rows(base / f"constraints-v4-{k}") for k in ("local", "model")},
        "permissions": permission_data(base),
        "consent": permission_data(base, "consent-v4"),
        "intent": permission_data(base, "intent-v5"),
        "fragments": permission_data(base, "fragments-v5"),
        "prices": price_data(base / "prices-v5", images),
        "rows": row_data(base / "rows-v4"),
        "phrasing": phrasing_data(base / "phrasing-v5"),
        "directory": directory_data(base / "directory-v5", images),
        "transfer": transfer_data(base / "transfer-v5", images),
        "timetable": timetable_data(base / "timetable-v5", images),
        "rowRetests": {
            variant: row_data(base / f"rows-v4-{variant}")
            for variant in ("answer", "format", "direct")
        },
        "decisions": decision_data(base / "decision-v4"),
        "retry": retry_data(base, images),
        "lookup": lookup_data(base / "lookup-v5", images),
        "stops": replayed_stops(base),
        "library": {
            f"{version}_{policy}": library_data(base / f"reveal-{version}-{policy}", images)
            for policy in ("model", "probe")
            for version in ("v3", "v4")
        }
        | {
            "v4_rows": library_data(base / "reveal-v4-rows", images),
            "v4_guard": library_data(base / "reveal-v4-guard", images),
            "v4_guidance": library_data(base / "reveal-v4-guidance", images),
            "v4_answer": library_data(base / "reveal-v4-answer", images),
        },
        "images": images,
        "memory": recall(base / "recall-v4"),
        "fields": field_cases(base / "fields-v4"),
        "guidance": field_cases(base / "fields-v4-guidance", guidance=True),
        "claims": claims_data(claims),
        "bench": {
            k: bench(base / name)
            for k, name in (
                ("v3", "lab-v3-control"),
                ("v4", "lab-v4-auto"),
                ("reuse", "lab-v4-navigation"),
                ("mini3", "miniwob-v3-control"),
                ("mini", "miniwob-v4-auto"),
                ("fixed", "miniwob-v4-fields"),
            )
        },
        "observe": load(base / "observe-v4/summary.json")["rows"],
    }


def embedded_evidence(data: Data) -> str:
    """Serialize evidence for an inert script element, including untrusted page text."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    for char in "<>&\u2028\u2029":
        payload = payload.replace(char, f"\\u{ord(char):04x}")
    return payload


def render(data: Data) -> str:
    shell = (ASSETS / "index.html").read_text(encoding="utf-8")
    scripts = "\n".join((ASSETS / f"{name}.js").read_text(encoding="utf-8") for name in MODULES)
    return (
        shell.replace("<!--MARK-->", (ROOT / "src/webpilot/web/static/mark.svg").read_text())
        .replace("/*STYLE*/", (ASSETS / "style.css").read_text(encoding="utf-8"))
        .replace("/*SCRIPT_HASH*/", script_hash(scripts.encode()))
        .replace("/*APP*/", scripts)
        .replace("<!--PAYLOAD-->", embedded_evidence(data))
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=OUTPUT)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = render(assemble()).encode()
    digest = hashlib.sha256(payload).hexdigest() + "\n"
    bundled = args.out.resolve() == OUTPUT.resolve()
    if args.check:
        if args.out.read_bytes() != payload:
            parser.error("离线页面与所附数据不同")
        if bundled and STAMP.read_text() != digest:
            parser.error("工作台所用的实验页校验值已过期")
        print("已复算离线实验页")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_bytes(payload)
        if bundled:
            STAMP.write_text(digest, encoding="ascii")
        print(args.out, len(payload))


if __name__ == "__main__":
    main()
