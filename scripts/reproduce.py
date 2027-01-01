"""Validate a saved benchmark and optionally replay its plan from the matching source."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from webpilot.config import Settings
from webpilot.eval.benchmark import fingerprint_code
from webpilot.eval.gym import miniwob_path
from webpilot.eval.miniwob import FIXTURE_SHA256, fixture_digest
from webpilot.eval.report import Manifest, Report, Trial
from webpilot.models import Policy, Status

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = ROOT / "reports" / "versions"
V3 = "ecf0039c349634529934e29ac53a2ac24ce4bdeb735d84fa1ea1b8345e00222d"
ARCHIVE_SHA = "2a2d52e3030c6eae0b5c663627a77f1b5c73b49e45e84078559b64a21f8f135c"
WRITE_STUDY = "ae81a9f9e71ca01c98c21fccb7adfbdc7e85aeb1611b0b1fddef3daed3d5a8ac"
V4 = "2a755bb66a814b7a66825ec2772578f97f732dd9b64bfe17c5d51baa88e92471"
V4_FINAL = "10ba566a591f9f89c1ee106a57ddc28a0b49658f5ec58e85c9e6156dd9583544"
V4_PERMISSIONS = "25dd5d81f11f0e5514610d8feeabe539dbbd61e5ca08e68df4382b1590e08106"
V4_CONSENT = "befe0a176be257ef98b00b07d2996b6d5938b03a657089cc962369ad287e9be9"
V4_ROWS = "fcc9fff0843128b6e45c787f3bf04072a2754d2f7feafa53f8a593abf277a16f"
V4_STOPS = "b7c0cfed700ff13185581fc8be5a1f9018a9e9acd3ec3b2f1ad85b4fa4b923e0"
V4_FIELDS = "a7f7710138bb39f110117ab5937c3a9aee422205c13f27d363154f6d585520ce"
V4_GUARD = "5de114682c39985e10e0572a3c1100483b79aa6a9b9e54943912f38cea3b2524"
V4_GUIDANCE = "b4ede9e66bb1dc9358a4257726d637e11cb35995a22b7e1cd265c8c889264ba4"
V4_ANSWER = "64d8c43e775dec074ace02a15177ec635d117c748ca30fce654157e1643a976c"
V4_FORMAT = "92c043e7c963e534a1d9060ba53022455cf65d41a22c5eac19f016407790bc0d"
V4_DIRECT = "a21e49c0dc211729b526b6154968951c1a1725f455aa1619a06bc949fdb3fb4d"
V5_SPOKEN = "37a19d39661b309841f800fa4a1fdbbc07ddebf7340751964d50d36a0eea69db"
V5_DISCOVERY = "8186be5fbd2706fb96883e295ce2c76fdaa094257b351764669c283f03907d92"
V5_ROUTING = "f6b2e11889e365a558ec24468ab5bd603803864c0b78cea6cb43cc20672c91d6"
V5_TIME = "e108f676d59990eee4de68de436284a3e80796571167a447c97e131bc4137449"
V5_LOOKUP = "f748cf4b0de6f21717da825e89ae01d5482f99b44245d8d9eee37f1355f5c7de"
V5_REQUESTS = "1f4ac0d1a1e223f8126bb4189a66363646bebd86ca6d35bb5e0ad9196ed8be97"
V5_TERMS = "81a2dc1effc673b98328bdb34d0cd331649d18a24567a3b5511e7615b994a2d5"
V5_PRICE = "1e4e6ae9484ad886ce4c678ef2483a851f03ca28e545b6c1223828f3807382e1"
V5_ESTIMATE = "83410ca535ba276b1e0c8ad4a4a63a7db2fc1f61264bf71574bdf4727b37ce2a"
V5_CONFIRM = "3a602052b3526d37f0ae79c9e5b78f846807b11e73c1c39409babc4552f0d1e9"
V5_RECEIPT = "eb5b900e09172886d3dd3e9eb75ce287eb98c194e06a050ab2272380af4c358c"
V5_FRAGMENTS = "a0c48c8a40be8cc24653f4b0326ac4e8df4f0d363e2bbc077f0813bcef74654a"
V5_EMPHASIS = "a40cc87873854c26ea324f656cf0bc9d81317e8116ed3bbde2616855abdf290f"
V5_WEEKDAY = "5ed304bc0cdd2e76fbd3df68f8c9a932eb9bb1b9a02699f9ac5737095335dbe0"
V5_PRE_RETRY = "63f5553bb1300a589067a50f2b50f7654ab2759805607deb398c0e2b7019a779"
V5_FIELD_RETRY = "46e241ec08a7844add5cdb8e7fa0903a41e6f94627425eff4276c87450f1df88"
V5_FIELD_EVIDENCE = "bc3ff75babf0485183c170e028e0fc8b52fb6772f5c420a79ffbbcabf71d0670"
V5_ROW_POSITION = "92601f3c4c404e6140f51c6193b35f25a4f7f2d5afd5bc6623e4398ba182bbc6"
SNAPSHOTS = {
    V5_ROW_POSITION: (
        "v5-row-position.zip",
        "a19444be9fde743e0dab30e9ca02b72ccf188684ec3c0d7fcc062e190ccf4cfe",
    ),
    V5_FIELD_EVIDENCE: (
        "v5-field-evidence.zip",
        "52379bcdb6018697c8e417ab6b8184e386fe444ce6591e8c7128577c92e9e079",
    ),
    V5_FIELD_RETRY: (
        "v5-field-retry.zip",
        "ff2b587a1384b2bc1c743427762476403ee9505ad912a28cc5409793ead26c04",
    ),
    V5_PRE_RETRY: (
        "v5-pre-retry.zip",
        "c6f77a330e56eda97d16268ed2cb8b50c1b05c67e910c158d6e92a81a54641db",
    ),
    V5_WEEKDAY: (
        "v5-weekday.zip",
        "55b70c8090f5e7788342c12a8f7ede50cae2bfca24992c7245a87b62468a9b21",
    ),
    V5_EMPHASIS: (
        "v5-emphasis.zip",
        "2d8c245032bd6ca040e9d3da3e7cd2668a5209996db75bb7f70dd479f4767781",
    ),
    V5_FRAGMENTS: (
        "v5-fragments.zip",
        "b8210802b8fac7c11f301285647fa1c2147ca0538a18fe208655f64f6208a9a4",
    ),
    V5_RECEIPT: (
        "v5-receipt.zip",
        "c16dfbeaabb80739fa58fca5d0674bc2c8652aea57ca2b4f6f0c2b0d69827100",
    ),
    V5_CONFIRM: (
        "v5-confirm.zip",
        "5b91417cfaf39c490930fba7b2fe7060720bf7f649c09655c87e213ea6055ea0",
    ),
    V5_ESTIMATE: (
        "v5-estimate.zip",
        "496df1d38c755a3db784a9967e7327d2705e22b3883858d6f1980a984965aa19",
    ),
    V5_PRICE: (
        "v5-price.zip",
        "8364b58463800a47ca709a66c2c7ea8f5371191cdaa7a66d5f7e0693b6d34baf",
    ),
    V5_TERMS: (
        "v5-terms.zip",
        "28bb27f650e6211d527696fdcd95a0e6f11080d79de884ba85a3ef8c7a5ea5ec",
    ),
    V5_REQUESTS: (
        "v5-requests.zip",
        "01279c8a6b9454c0b1788373d34102e541a685e6e45b41bbd8f9e2d913d0f9c4",
    ),
    V5_LOOKUP: (
        "v5-lookup.zip",
        "adafb8afdae30b107a334f2966dcf2f22151da544d1f1a1779c1ddfe06e5b191",
    ),
    V5_TIME: (
        "v5-time.zip",
        "b5d0e21edecffd01b6fdc7c3908ff06843e86984355d19fac589329c17ad873a",
    ),
    V5_ROUTING: (
        "v5-routing.zip",
        "1c0cc76f7ec758317a48018a064e022fe6abac628a9d5921f4938908eaf0bfcc",
    ),
    V5_DISCOVERY: (
        "v5-discovery.zip",
        "163ccb332ceffca2cb71999aeed37f953c3dacd4c7121fb59ffe014cb5145b9b",
    ),
    V5_SPOKEN: (
        "v5-spoken.zip",
        "d71cfeeb99522e0c927802f4626460f5a89ed3b306398807932347ad66b737eb",
    ),
    V4_DIRECT: (
        "v4-direct.zip",
        "85adfaaf3d10537312838a2b5d3998d7772d0e89a896cb5cd2c7622660aa88a5",
    ),
    V4_FORMAT: (
        "v4-format.zip",
        "78752c51a86ad4a91447936d51d8f62540a13758226aa1832c0b08cc379ef3eb",
    ),
    V4_ANSWER: (
        "v4-answer.zip",
        "18447670745f8598746fafad4a10e87e63f8938cc8aba33db0bb026a3f6aa4eb",
    ),
    V4_GUIDANCE: (
        "v4-guidance.zip",
        "686d5558d981f6a6333e68908bcf62c4370c00487470a685dcc727f13cd73767",
    ),
    V4_GUARD: (
        "v4-guard.zip",
        "d66658b8035e7c6d904f388e6243351eb6717a69f0c63b1efb37d0913cf26456",
    ),
    V4_FIELDS: (
        "v4-fields.zip",
        "6f910deaa8d542df579a012b5a9d0d54e706b5f89f0c3f221ecb89e4e7ff6525",
    ),
    V4_STOPS: (
        "v4-stops.zip",
        "f09d1415fb8b4d1b21e8e87e7cd073728206e150811227ca6ce823899bf2b4e3",
    ),
    V4_ROWS: (
        "v4-rows.zip",
        "e92d28773496e29e10c5553dea75ac8ef2147db465350f520ede116888092f03",
    ),
    V4_CONSENT: (
        "v4-consent.zip",
        "553a49baeb55ca370dbc1e53eaba1a7f17ebf9f5372401f9de142183bc726b2b",
    ),
    V4_PERMISSIONS: (
        "v4-permissions.zip",
        "cc41d3d170ba4ad5446d0c50027ca76ba8b3eaa3eafe33ae8bf360acba9c01f6",
    ),
    V4_FINAL: (
        "v4-final.zip",
        "73387672bd2309aee053434b28235a6a5c6f015a93aa2db9a175504a75b9ba4c",
    ),
    V4: (
        "v4-core.zip",
        "c5a1809e1973246e30e1331409d8379df3941deb2f3c8c63d5f172c1429a4fdc",
    ),
    WRITE_STUDY: (
        "write-study-v1.zip",
        "b8a10cd17d734c09f1cf67caee376d1b83686ee462620e77fe128b10da25b8d5",
    ),
}
PATCHES = {
    "fa762e650cdb8e3e25651fac8cb991b96e01563fa99c670b8f27ab8e3fd7e78a": "76eb62b522c4fbbfe4a7af72c4f9b4b8497bc847d6ae5861b7f15842b43d2082",
    "78251ad74b5bd89d6bd4358463a042c69c7f35e8867e8b36c8f09fd296ec00b5": "90dec76053ca329016898f8af29e3dcf7e7ad7d6e39b5a0c0d99b23c725accc5",
}


def _pinned(filename: str, digest: str) -> bytes:
    path = VERSIONS / filename
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"没有随项目附带的复现文件 {filename}")
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError(f"复现文件校验失败 {filename}")
    return payload


def archived_v3() -> zipfile.ZipFile:
    """Only load the exact local baseline, never a file supplied by a report."""
    return zipfile.ZipFile(io.BytesIO(_pinned("v3-source.zip", ARCHIVE_SHA)))


def verify_archived_lab(source: Path) -> None:
    """The V1–V3 controls share the frozen V3 shop, including all its static assets."""
    lab = source / "webpilot/lab"
    prefix = "src/webpilot/lab/"
    with archived_v3() as archive:
        static = {
            item.removeprefix(prefix)
            for item in archive.namelist()
            if item.startswith(prefix + "static/") and not item.endswith("/")
        }
        actual = {p.relative_to(lab).as_posix() for p in (lab / "static").rglob("*") if p.is_file()}
        if not static or static != actual:
            raise ValueError("实验网页文件集与归档不同，无法对照复核")
        for name in sorted(static | {"world.py", "scenarios.py"}):
            if (lab / name).read_bytes() != archive.read(prefix + name):
                raise ValueError(f"实验网页或任务已改变，无法对照复核 lab/{name}")


def study_version(code: str) -> bool:
    """Only accept a known local snapshot or this checkout."""
    if code == fingerprint_code():
        return True
    if code in SNAPSHOTS:
        with prepared_source(code) as source:
            verify_source(code, source)
        return True
    if code != V3:
        return False
    with archived_v3() as archive:
        return archive.testzip() is None


@contextmanager
def prepared_source(expected: str) -> Iterator[Path]:
    """V1 and V2 are reverse diffs against V3, independent of later working trees."""
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ValueError("报告中的源码指纹格式无效")
    if expected != V3 and expected not in PATCHES and expected not in SNAPSHOTS:
        # A report can be checked while PYTHONPATH points at the older
        # runner. A recognized archive always wins over the working tree.
        if expected == fingerprint_code():
            yield ROOT / "src"
            return
        raise ValueError("此版本没有随项目附带的复现源码")
    with tempfile.TemporaryDirectory(prefix="webpilot-repro-") as base:
        work = Path(base)
        bundle = (
            zipfile.ZipFile(io.BytesIO(_pinned(*SNAPSHOTS[expected])))
            if expected in SNAPSHOTS
            else archived_v3()
        )
        with bundle as archive:
            archive.extractall(work)
        if expected in PATCHES:
            patch = _pinned(expected + ".patch", PATCHES[expected])
            subprocess.run(
                ["git", "apply", "--no-index", "--whitespace=nowarn", "-"],
                input=patch,
                cwd=work,
                check=True,
            )
        yield work / "src"


def verify_source(expected: str, source: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(source)
    output = subprocess.check_output(
        [
            sys.executable,
            "-c",
            "from webpilot.eval.benchmark import fingerprint_code; print(fingerprint_code())",
        ],
        cwd=ROOT,
        env=env,
        text=True,
    )
    if output.strip() != expected:
        raise ValueError("源码指纹不一致，已停止复现")
    return env


def replay_args(manifest: Manifest, target: Path, resume: bool) -> list[str]:
    plan = manifest.experiment
    limit = plan.budget
    args = [
        sys.executable,
        "-m",
        "webpilot",
        "bench",
        "--suite",
        plan.suite,
        "--policy",
        plan.policy,
        "--cases",
        *plan.cases,
        "--seeds",
        *map(str, plan.seeds),
        "--modes",
        *plan.modes,
        "--max-steps",
        str(limit.steps),
        "--timeout",
        str(limit.seconds),
        "--replans",
        str(limit.replans),
        "--token-budget",
        str(limit.tokens),
        "--context-chars",
        str(limit.context_chars),
        "--out",
        str(target),
    ]
    args.extend(["--action-timeout-ms", str(limit.action_ms)])
    if plan.reuse_navigation:
        args.append("--reuse-navigation")
    if getattr(plan, "finish_from_receipt", False):
        args.append("--finish-from-receipt")
    if resume:
        args.append("--resume")
    return args


def check_model(manifest: Manifest, env: dict[str, str]) -> None:
    if manifest.experiment.policy != Policy.MODEL:
        return
    settings = Settings.load(ROOT / ".env")
    runtime = manifest.runtime
    local = settings.model.local
    if (runtime["backend"] == "local") != local or settings.model.model != runtime["model"]:
        raise ValueError("当前模型名称或推理位置与原实验不同，请检查 .env。未发出请求。")
    env["WEBPILOT_RESPONSE_FORMAT"] = runtime["response_format"]
    env["WEBPILOT_MODEL_TIMEOUT"] = runtime["model_timeout"]
    env["WEBPILOT_MAX_OUTPUT"] = runtime["max_output"]
    if "context_window" in runtime:
        env["WEBPILOT_CONTEXT_WINDOW"] = runtime["context_window"]
    for key in ("input_price", "output_price"):
        rate = runtime.get(key, "None")
        env["WEBPILOT_" + key.upper()] = "" if rate == "None" else rate


def read_report(source: Path) -> Report:
    """Check both the aggregate and its independent copies on disk."""
    file = source / "report.json" if source.is_dir() else source
    report = Report.model_validate_json(file.read_bytes())
    exp = report.manifest.experiment
    engine = "playwright" if exp.suite == "lab" else "browsergym"
    ids: set[str] = set()
    for trial in report.trials:
        result, trace = trial.result, trial.trace
        metrics = result.metrics
        recorded = sum(step.tokens for step in trace)
        # A timeout can happen after billing a request but before committing the step.
        interrupted = result.status in {Status.TIMEOUT, Status.CANCELLED} or result.error_code in {
            "browser_error",
            "page_changed",
            "blocked",
            "gym_worker",
        }
        if (
            result.id in ids
            or result.engine != engine
            or not result.status.terminal
            or (result.status == Status.SUCCEEDED and not trial.success)
            or len(trace) != metrics.steps
            or not 0 <= metrics.steps <= exp.budget.steps
            or [s.index for s in trace] != list(range(1, len(trace) + 1))
            or recorded > metrics.usage.tokens
            or (not interrupted and recorded != metrics.usage.tokens)
        ):
            raise ValueError(f"任务 {trial.key} 的轨迹、终态或计量不一致")
        ids.add(result.id)
    if source.is_dir():
        manifest = Manifest.model_validate_json((source / "manifest.json").read_bytes())
        if report.manifest != manifest:
            raise ValueError("manifest.json 与报告的实验配置不一致")
        rows = (source / "trials.jsonl").read_bytes().splitlines()
        if [Trial.model_validate_json(line) for line in rows] != report.trials:
            raise ValueError("trials.jsonl 与报告的原始轨迹不一致")
        table = (source / "runs.csv").read_text(encoding="utf-8-sig")
        if table.splitlines() != report.csv_text().splitlines():
            raise ValueError("runs.csv 与报告的逐次指标不一致")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="报告目录或 report.json 文件")
    parser.add_argument("--out", type=Path, help="指定新的输出目录后才会调用模型或浏览器")
    parser.add_argument("--resume", action="store_true", help="在 --out 目录续跑未完成的复现实验")
    args = parser.parse_args()
    if args.resume and not args.out:
        parser.error("--resume 需要 --out")
    try:
        report = read_report(args.report)
        manifest = report.manifest
        with prepared_source(manifest.fingerprint) as source:
            env = verify_source(manifest.fingerprint, source)
            print(
                f"已核对 {len(report.trials)} 条记录、汇总表与源码 {manifest.fingerprint}",
                flush=True,
            )
            if not args.out:
                return 0
            if manifest.experiment.suite == "miniwob":
                expected = manifest.runtime.get("miniwob_sha256", FIXTURE_SHA256)
                if fixture_digest(miniwob_path(), manifest.experiment.cases) != expected:
                    raise ValueError("MiniWoB++ 本地页面或脚本与本次实验不同，已停止复现")
            check_model(manifest, env)
            command = replay_args(manifest, args.out.resolve(), args.resume)
            return subprocess.call(command, cwd=ROOT, env=env)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    raise SystemExit(main())
