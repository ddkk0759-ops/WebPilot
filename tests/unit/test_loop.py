from collections import deque

import pytest

from webpilot.agent.loop import AgentLoop, Events
from webpilot.agent.planner import PlannerError
from webpilot.browser.network import Blocked
from webpilot.models import (
    Action,
    Budget,
    Check,
    Decision,
    Element,
    Observation,
    Outcome,
    RunRequest,
    Status,
    Usage,
)

CLICK = Decision(action=Action(tool="click", target=1), intent="进入结果页")
FINISH = Decision(action=Action(tool="finish", value="结果"), intent="核验")
INSPECT = Decision(action=Action(tool="inspect"), intent="消除歧义")


def loop(**limits):
    return AgentLoop("fixture", RunRequest(goal="读取结果", budget=Budget(**limits)), Steps())


class Steps(Events):
    def __init__(self):
        self.records = []
        self.totals = []
        self.checkpoints = 0

    async def checkpoint(self):
        self.checkpoints += 1

    async def completed(self, step, metrics):
        self.records.append(step)
        self.totals.append(metrics)


class Script:
    def __init__(self, *moves, tokens=7):
        self.moves = iter(moves)
        self.usage = Usage(calls=1, input_tokens=tokens, cost_usd=0.05)
        self.contexts = []

    async def decide(self, turn):
        self.contexts.append(turn.context)
        move = next(self.moves)
        if isinstance(move, Exception):
            raise move
        return move


class Environment:
    def __init__(self, *responses, terminal=None, checks=()):
        self.responses = deque(responses)
        self.checks = deque(checks)
        self.end = terminal
        self.forced = []
        self.actions = []
        self.answers = []

    async def observe(self, goal, *, force_vision=False):
        self.forced.append(force_vision)
        return Observation(
            url="https://test.invalid/",
            title="网页",
            text="结果",
            channels=["dom", "vision"] if force_vision else ["dom"],
            fingerprint="a",
            elements=[Element(id=1, name="结果", role="link")],
        )

    async def act(self, decision, observation):
        self.actions.append(decision.action)
        if self.responses:
            answer = self.responses.popleft()
            if isinstance(answer, Exception):
                raise answer
            return answer
        return Outcome(ok=True, changed=False, detail="无变化")

    async def verify(self, observation, answer):
        self.answers.append(answer)
        return self.checks.popleft() if self.checks else Check(passed=True, detail="OK")

    def terminal(self):
        return self.end


@pytest.mark.parametrize(
    ("where", "phase", "calls"),
    [
        ("observe", "读取页面", 0),
        ("decide", "等待模型决策", 1),
        ("act", "执行页面操作", 1),
        ("verify", "核验回答", 1),
    ],
)
async def test_timeout_distinguishes_waits_without_recording_an_unfinished_step(
    monkeypatch, where, phase, calls
):
    from contextlib import asynccontextmanager

    from webpilot import runtime
    from webpilot.config import Settings

    env = Environment()
    planner = Script(FINISH if where == "verify" else CLICK)

    @asynccontextmanager
    async def session(*args):
        yield env

    async def stuck(*args, **kwargs):
        raise TimeoutError("sensitive page contents")

    monkeypatch.setattr(runtime, "open_session", session)
    monkeypatch.setattr(runtime, "PlaywrightEnv", lambda _: env)
    monkeypatch.setattr(planner if where == "decide" else env, where, stuck)
    steps = Steps()
    result = await runtime.run(
        RunRequest(goal="读取结果", policy="model"),
        settings=Settings(),
        browser=object(),
        planner=planner,
        events=steps,
    )
    assert result.status == Status.TIMEOUT and result.error_code == "timeout"
    assert result.reason == f"第 1 步{phase}时超时"
    assert not steps.records and result.metrics.steps == 0
    assert result.metrics.usage.calls == calls


async def test_timeout_preserves_prior_steps_and_clears_action_during_cleanup():
    state = loop()
    with pytest.raises(TimeoutError):
        await state.drive(Environment(), Script(CLICK, TimeoutError()))
    result = state.timeout_result()
    assert result.reason == "第 2 步等待决策时超时"
    assert result.metrics.steps == 1 and result.metrics.usage.calls == 2
    state.finishing()
    assert state.timeout_result().reason == "结束任务时超时"


@pytest.mark.parametrize("error", ["stale", "page_changed", "action_timeout"])
async def test_transient_errors_replan_with_one_visual_observation(error):
    env = Environment(
        Outcome(ok=False, detail="目标需要重新定位", code=error),
        Outcome(ok=True, changed=True, detail="已定位", relocated=True),
    )
    script = Script(CLICK, CLICK, FINISH)
    agent = loop()
    result = await agent.drive(env, script)
    assert result.status == Status.SUCCEEDED and result.answer == "结果"
    assert result.check.independent and result.check.passed
    assert env.forced == [False, True, False]
    assert "目标需要重新定位" in script.contexts[1]
    assert [step.replan for step in agent.events.records] == [True, False, False]
    assert result.metrics.replans == result.metrics.relocations == result.metrics.vision_steps == 1
    assert agent.events.checkpoints == 6
    assert [m.usage.calls for m in agent.events.totals] == [1, 2, 3]
    assert result.metrics.usage.cost_usd == 0.15
    assert result.metrics.actions == 2


async def test_identical_proposals_do_not_reset_the_previous_no_change_guard():
    env = Environment()
    agent = loop(replans=5)
    result = await agent.drive(env, Script(CLICK, CLICK, CLICK, CLICK, FINISH))
    assert result.status == Status.SUCCEEDED
    assert result.metrics.actions == len(env.actions) == 1
    assert result.metrics.loops == 3
    assert result.metrics.usage.calls == 5


async def test_cycle_block_is_not_counted_as_browser_action():
    env = Environment()
    result = await loop().drive(env, Script(CLICK, CLICK, FINISH))
    assert result.status == Status.SUCCEEDED
    assert result.metrics.steps == 3
    assert result.metrics.actions == len(env.actions) == 1
    assert result.metrics.loops == result.metrics.replans == 1
    assert env.forced == [False, False, True]


async def test_inspect_only_changes_perception():
    env = Environment()
    result = await loop().drive(env, Script(INSPECT, FINISH))
    assert result.status == Status.SUCCEEDED
    assert env.forced == [False, True]
    assert result.metrics.actions == 0


async def test_rejected_completion_requires_another_independent_check():
    checks = (Check(passed=False, detail="数据不完整"), Check(passed=True, detail="已核对"))
    env = Environment(checks=checks)
    planner = Script(FINISH, CLICK, FINISH)
    result = await loop().drive(env, planner)
    assert result.status == Status.SUCCEEDED
    assert len(env.answers) == 2 and "数据不完整" in planner.contexts[1]
    assert result.metrics.replans == 1 and result.check.detail == "已核对"


@pytest.mark.parametrize("passed", [False, True])
async def test_unverified_answers_never_count_as_success(passed):
    check = Check(passed=passed, independent=False, detail="没有独立断言")
    env = Environment(checks=[check])
    result = await loop().drive(env, Script(FINISH))
    assert result.status == Status.UNVERIFIED
    assert result.answer == "结果" and result.check == check
    assert result.metrics.replans == 0
    terminal = await loop().drive(Environment(terminal=check), Script(CLICK))
    assert terminal.status == Status.UNVERIFIED and terminal.error_code == "unverified"


async def test_browsergym_reward_is_terminal_without_an_extra_finish_call():
    env = Environment(terminal=Check(passed=True, detail="reward = 1"))
    result = await loop().drive(env, Script(CLICK))
    assert result.status == Status.SUCCEEDED and result.check.passed
    assert result.metrics.steps == 1 and not env.answers
    env = Environment(terminal=Check(passed=False, detail="reward = 0"))
    result = await loop().drive(env, Script(CLICK))
    assert result.status == Status.FAILED and result.error_code == "no_reward"


@pytest.mark.parametrize(
    ("moves", "limits", "code", "steps", "actions"),
    [
        ((CLICK,), {"tokens": 4}, "token_limit", 1, 0),
        ((CLICK,), {"tokens": 7}, "token_limit", 1, 1),
        ((CLICK,), {"steps": 1}, "step_limit", 1, 1),
        ((CLICK, CLICK), {"replans": 0}, "loop", 2, 1),
        ((PlannerError("model_http", "无权访问"),), {}, "model_http", 1, 0),
        (
            (PlannerError("invalid_decision", "非法", retryable=True),) * 2,
            {"replans": 1},
            "invalid_decision",
            2,
            0,
        ),
    ],
)
async def test_failures_stop_at_budget_or_nonrecoverable_event(moves, limits, code, steps, actions):
    env = Environment()
    agent = loop(**limits)
    result = await agent.drive(env, Script(*moves))
    assert result.status == Status.FAILED and result.error_code == code
    assert result.metrics.steps == steps and result.metrics.actions == len(env.actions) == actions
    assert result.metrics.usage.tokens == 7 * steps
    assert len(env.forced) == steps
    assert not agent.events.records[-1].replan


async def test_blocked_request_stops_even_when_replan_budget_remains():
    result = await loop().drive(Environment(Blocked("超出范围")), Script(CLICK))
    assert result.status == Status.FAILED and result.error_code == "blocked"
    assert result.metrics.replans == 0


async def test_transport_recovers_when_provider_rejects_length_and_records_exact_input():
    import json

    import httpx

    from webpilot.agent.model import ModelPlanner
    from webpilot.config import ModelConfig

    class LongEnvironment(Environment):
        async def observe(self, goal, *, force_vision=False):
            obs = await super().observe(goal, force_vision=force_vision)
            obs.text = "一段较长的可见页面资料\n" * 900
            return obs

    payloads = []

    def respond(request):
        payloads.append(json.loads(request.content)["messages"][-1]["content"])
        if len(payloads) == 1:
            return httpx.Response(400, json={"error": {"code": "context_length_exceeded"}})
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"tool":"finish","intent":"核对","value":"结果"}'}}
                ],
                "usage": {"prompt_tokens": 580, "completion_tokens": 19},
            },
        )

    config = ModelConfig(context_window=10000)
    agent = loop()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await agent.drive(LongEnvironment(), ModelPlanner(config, client))
    assert result.status == Status.SUCCEEDED and result.metrics.replans == 1
    assert result.metrics.usage.calls == 2
    first, second = agent.events.records
    assert first.outcome.code == "context_limit" and first.replan and not first.decision
    assert second.context.char_limit == first.context_chars // 2
    assert second.context_chars <= second.context.char_limit < first.context_chars
    assert "压缩上下文" in second.context.text
    for actual, step in zip(payloads, agent.events.records, strict=True):
        assert actual.endswith(step.context.text)
        assert step.context_chars == len(step.context.text)
        assert step.context.recent_steps == step.index - 1


@pytest.mark.parametrize("image", [True, False])
async def test_context_window_includes_goal_image_and_response_space(image):
    import httpx

    from webpilot.agent.context import Turn, make_context
    from webpilot.agent.memory import TraceMemory
    from webpilot.agent.model import ModelPlanner, model_payload
    from webpilot.config import ModelConfig

    obs = await Environment().observe("读取结果")
    obs.text = "细节与更多内容" * 3000
    if image:
        obs.image = b"jpeg"
        obs.channels.append("vision")
    memory = TraceMemory()
    goal = "读取结果"
    text = make_context(goal, obs, memory, 6200, 8)
    turn = Turn(goal, obs, memory, 8, 19000, text)
    cfg = ModelConfig(context_window=4300)
    async with httpx.AsyncClient() as client:
        adapted, bound = ModelPlanner(cfg, client).fit_context(turn, 6200)
    assert len(adapted.context) <= bound < 6200
    assert "[1] link 结果" in adapted.context
    payload, estimated = model_payload(adapted, cfg)
    assert payload["max_tokens"] == cfg.max_output
    assert estimated + payload["max_tokens"] <= cfg.window


class LookupEnvironment(Environment):
    def __init__(self, *, changed=False, duplicate=False):
        super().__init__()
        self.changed = changed
        self.duplicate = duplicate

    async def observe(self, goal, *, force_vision=False):
        self.forced.append(force_vision)
        rows = "编号\n结果" + ("\n编号\n未知" if self.duplicate else "")
        return Observation(
            title="台账",
            url="https://test.invalid/item",
            text="雾川大桥\n" + rows,
            aligned_fields=2 if self.duplicate else 1,
            ax="heading: 雾川大桥\n" + rows,
            channels=["dom", "ax", "vision"] if force_vision else ["dom", "ax"],
            fingerprint="new" if self.changed and len(self.forced) > 1 else "original",
        )


@pytest.mark.parametrize(
    ("policy", "mode", "engine", "changed", "duplicate", "forced"),
    [
        ("model", "auto", "playwright", False, False, [False, False, True]),
        ("model", "auto", "playwright", True, False, [False, False, True, False]),
        ("model", "auto", "playwright", False, True, [False, True, False]),
        ("model", "auto", "browsergym", False, False, [False, True, False]),
        ("model", "dom", "playwright", False, False, [False, True, False]),
        ("local", "auto", "playwright", False, False, [False, True, False]),
    ],
)
async def test_format_retry_still_uses_normal_step_accounting_and_perceptual_fallback(
    policy, mode, engine, changed, duplicate, forced
):
    records = Steps()
    request = RunRequest(goal="查询雾川大桥的编号，只写结果。", policy=policy, mode=mode)
    agent = AgentLoop("retry", request, records, engine=engine)
    env = LookupEnvironment(changed=changed, duplicate=duplicate)
    planner = Script(
        PlannerError("invalid_decision", "无效动作", retryable=True),
        PlannerError("invalid_decision", "无效动作", retryable=True),
        FINISH,
    )
    result = await agent.drive(env, planner)
    assert result.status == Status.SUCCEEDED
    assert env.actions == [] and env.answers == ["结果"]
    assert result.metrics.usage.calls == 3 and result.metrics.usage.tokens == 21
    assert result.metrics.replans == 2
    assert env.forced == forced
    assert [step.context.text for step in records.records] == planner.contexts
    assert ['"value":"原文"' in prompt for prompt in planner.contexts] == [
        False,
        forced == [False, False, True],
        False,
    ]
