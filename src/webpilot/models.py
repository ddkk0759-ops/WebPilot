"""Typed boundary between the agent, browser, verifier, and observers."""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Mode(StrEnum):
    AUTO = "auto"
    DOM = "dom"
    AX = "ax"
    VISION = "vision"
    FUSION = "fusion"


class Policy(StrEnum):
    LOCAL = "local"
    MODEL = "model"


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED = "paused"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    UNVERIFIED = "unverified"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"

    @property
    def terminal(self) -> bool:
        return self not in (Status.QUEUED, Status.RUNNING, Status.PAUSED)


class Budget(Schema):
    steps: int = Field(16, ge=1, le=100)
    seconds: float = Field(180, ge=1, le=1800)
    tokens: int = Field(80_000, ge=1, le=2_000_000)
    replans: int = Field(4, ge=0, le=12)
    action_ms: int = Field(2500, ge=200, le=30_000)
    context_chars: int = Field(6200, ge=1000, le=40_000)


def _normal_text(value: object) -> object:
    return " ".join(value.split()) if isinstance(value, str) else value


FieldName = Annotated[str, Field(min_length=1, max_length=100), BeforeValidator(_normal_text)]


class RowCondition(Schema):
    column: FieldName
    value: Annotated[str, Field(min_length=1, max_length=200), BeforeValidator(_normal_text)]


RowFilters = Annotated[tuple[RowCondition, ...], Field(min_length=1, max_length=4)]


class FieldQuery(Schema):
    name: FieldName
    where: RowCondition | RowFilters | None = None

    @property
    def conditions(self) -> tuple[RowCondition, ...]:
        if not self.where:
            return ()
        return (self.where,) if isinstance(self.where, RowCondition) else self.where

    @model_validator(mode="after")
    def distinct_columns(self) -> Self:
        columns = [item.column for item in self.conditions]
        if self.name in columns:
            raise ValueError("定位行的列与要核验的列必须不同")
        if len(set(columns)) != len(columns):
            raise ValueError("定位条件中的列名不能重复")
        return self


# Never suggest a free-form web page string or echo the other cells. These
# approved categorical headers are only for suggestions, not for filtering.
CLARIFY_COLUMNS = frozenset(
    [
        "方向",
        "线路",
        "车次",
        "站名",
        "站点",
        "日期",
        "星期",
        "时段",
        "班次",
        "场次",
        "地区",
        "区域",
        "城市",
        "门店",
        "渠道",
        "分馆",
        "馆区",
        "场馆",
        "校区",
        "学期",
        "类别",
        "类型",
        "版本",
        "规格",
        "楼层",
        "楼栋",
        "分区",
        "票种",
        "书名",
        "季节",
        "Direction",
        "Route",
        "Station",
        "Day",
        "Date",
        "Region",
        "Branch",
        "City",
        "Store",
        "Channel",
        "Size",
        "Type",
        "Version",
        "Campus",
        "Term",
        "Edition",
    ]
)


class FieldClarification(Schema):
    """A visible column that separates all current matches. No cell values."""

    name: FieldName
    block: int = Field(ge=1, le=24)
    column: int = Field(ge=1, le=1024)
    matches: int = Field(ge=2, le=8)

    @model_validator(mode="after")
    def approved(self) -> Self:
        if self.name not in CLARIFY_COLUMNS:
            raise ValueError("无法提示该列名")
        return self

    def applies_to(self, query: FieldQuery) -> bool:
        return (
            1 <= len(query.conditions) < 4
            and self.name != query.name
            and all(c.column != self.name for c in query.conditions)
        )


class FieldEvidence(FieldQuery):
    """One-based positions in the source table or description list. No other cells."""

    source: Literal["table", "pair", "definition"]
    block: int = Field(ge=1)
    row: int = Field(ge=1)
    column: int = Field(ge=1)

    @model_validator(mode="after")
    def valid_position(self) -> Self:
        if (self.source == "table") != (self.where is not None):
            raise ValueError("按行查询需要同时指定定位条件和表格")
        if (self.source == "table" and self.row == 1) or (
            self.source != "table" and self.column != 2
        ):
            raise ValueError("字段位置必须指向内容，不能指向标题")
        return self


class RunRequest(Schema):
    scenario: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,40}$")
    goal: str = Field(default="", max_length=1200)
    start_url: str | None = Field(default=None, max_length=2048)
    expect_text: str | None = Field(default=None, min_length=1, max_length=300)
    expect_answer: str | None = Field(default=None, min_length=1, max_length=1000)
    expect_title: str | None = Field(default=None, min_length=1, max_length=240)
    expect_url: str | None = Field(default=None, min_length=1, max_length=2048)
    verify_field: FieldQuery | None = Field(default=None, exclude_if=lambda value: value is None)
    policy: Policy = Policy.LOCAL
    mode: Mode = Mode.AUTO
    seed: int = Field(default=42, ge=0, le=2**31 - 1)
    budget: Budget = Field(default_factory=Budget)
    record: bool = True
    pace_ms: int = Field(0, ge=0, le=3000)
    reuse_navigation: bool = Field(default=False, exclude_if=lambda value: not value)
    stop_on_evidence: bool = Field(default=False, exclude_if=lambda value: not value)
    finish_from_receipt: bool = Field(default=False, exclude_if=lambda value: not value)
    confirm_writes: bool = Field(default=False, exclude_if=lambda value: not value)

    @model_validator(mode="after")
    def valid_task(self) -> Self:
        if self.confirm_writes and (self.start_url or (self.scenario or "").startswith("miniwob-")):
            raise ValueError("逐次确认仅用于工作台中的模拟商城")
        if not self.scenario and not self.goal:
            raise ValueError("请指定预置任务或输入自然语言目标")
        if self.scenario and self.start_url:
            raise ValueError("预置任务只能在内置实验站点运行")
        if self.start_url and self.policy != Policy.MODEL:
            raise ValueError("自定义站点需要模型策略")
        if self.verify_field and not self.start_url:
            raise ValueError("字段核验仅用于指定起始网址的外部只读任务")
        if self.reuse_navigation and (
            self.start_url
            or self.policy != Policy.MODEL
            or self.mode != Mode.AUTO
            or (self.scenario or "").startswith("miniwob-")
        ):
            raise ValueError("仅内置商城的模型自动模式支持复用只读导航")
        if self.stop_on_evidence and (
            self.start_url
            or self.policy != Policy.MODEL
            or self.mode != Mode.AUTO
            or (self.scenario or "").startswith("miniwob-")
        ):
            raise ValueError("仅内置商城的模型自动模式支持复核后提前停止")
        if self.finish_from_receipt and (
            self.start_url
            or self.policy != Policy.MODEL
            or self.mode != Mode.AUTO
            or (self.scenario or "").startswith("miniwob-")
        ):
            raise ValueError("仅内置商城的模型自动模式支持从回执整理答案")
        return self


class Box(Schema):
    x: float
    y: float
    width: float
    height: float

    def on_screen(self, width: int, height: int) -> bool:
        return (
            self.width > 0
            and self.height > 0
            and self.x < width
            and self.y < height
            and self.x + self.width > 0
            and self.y + self.height > 0
        )


class ScrollRange(Schema):
    top: int = Field(ge=0)
    limit: int = Field(gt=0)
    viewport: int = Field(gt=0)

    def can_move(self, direction: str) -> bool:
        return self.top < self.limit if direction == "down" else self.top > 0


class Element(Schema):
    id: int = Field(ge=1)
    ref: str = Field(exclude=True, default="")
    role: str
    name: str = ""
    text: str = ""
    context: str = ""
    # A displayed input may contain significant leading or trailing whitespace.
    value: Annotated[str, StringConstraints(strip_whitespace=False)] = ""
    href: str = ""
    disabled: bool = False
    checked: bool | None = None
    options: list[str] = Field(default_factory=list)
    box: Box | None = None
    visible: bool = True
    sensitive: bool = False
    visual_color: str = ""
    listener: bool = Field(default=False, exclude_if=lambda value: not value)
    popup: bool = Field(default=False, exclude_if=lambda value: not value)
    center_covered: bool = Field(default=False, exclude_if=lambda value: not value)
    panel_active: bool | None = Field(default=None, exclude_if=lambda value: value is None)
    scroll: ScrollRange | None = Field(default=None, exclude_if=lambda value: value is None)

    @property
    def signature(self) -> str:
        """Independent of unstable DOM ids and page coordinates."""
        fields = (self.role, self.name, self.context, self.href)
        return repr((*fields, "listener") if self.listener else fields)


class Tab(Schema):
    id: int
    title: str
    current: bool


class UnnumberedLabel(Schema):
    """Visible text on a different row from a control with the same name."""

    name: str = Field(min_length=1, max_length=60)
    row: str = Field(min_length=1, max_length=180)


class GridShape(Schema):
    """Physical layout of one visible, unmerged table, including the header row."""

    rows: int = Field(ge=2, le=16)
    columns: int = Field(ge=2, le=12)


class Observation(Schema):
    url: str
    title: str
    tabs: list[Tab] = Field(default_factory=list)
    text: str = ""
    ax: str = ""
    elements: list[Element] = Field(default_factory=list)
    unnumbered: list[UnnumberedLabel] = Field(
        default_factory=list, max_length=6, exclude_if=lambda labels: not labels
    )
    # The original text is sufficient for replays. A count attests the row
    # structure and placement at capture time without retaining any more text.
    aligned_fields: int = Field(default=0, ge=0, le=8, exclude_if=lambda count: not count)
    # Visible two-cell rows in a form. No expected values or evaluator state.
    form_rows: int = Field(default=0, ge=0, le=12, exclude_if=lambda count: not count)
    # A previously verified table-to-form mapping disappeared on the same task.
    form_lost: bool = Field(default=False, exclude_if=lambda lost: not lost)
    grid_shapes: list[GridShape] = Field(
        default_factory=list, max_length=4, exclude_if=lambda shapes: not shapes
    )
    width: int = 1100
    height: int = 720
    scroll_y: int = 0
    document_height: int = 0
    fingerprint: str = ""
    image: bytes | None = Field(default=None, exclude=True)
    preview: bytes | None = Field(default=None, exclude=True)
    channels: list[str] = Field(default_factory=list)
    rationale: str = ""
    page_key: str = Field(default="", exclude=True)
    truncated: bool = False
    modal: bool = False

    def element(self, target: int | None) -> Element | None:
        return next((el for el in self.elements if el.id == target), None)


class Tool(StrEnum):
    CLICK = "click"
    HOVER = "hover"
    FILL = "fill"
    SELECT = "select"
    CHECK = "check"
    PRESS = "press"
    SCROLL = "scroll"
    WAIT = "wait"
    BACK = "back"
    TAB = "tab"
    INSPECT = "inspect"
    FINISH = "finish"
    STOP = "stop"


TARGETED = {Tool.CLICK, Tool.HOVER, Tool.FILL, Tool.SELECT, Tool.CHECK}
KEYS = {"Enter", "Escape", "Tab", "ArrowDown", "ArrowUp", "Space"}


class Action(Schema):
    tool: Tool
    target: int | None = Field(default=None, ge=1, le=10000, strict=True)
    value: str = Field(default="", max_length=1000)

    @model_validator(mode="after")
    def valid_args(self) -> Self:
        if self.tool in TARGETED | {Tool.TAB} and self.target is None:
            raise ValueError("操作需要一个有效编号")
        if (
            self.tool not in TARGETED | {Tool.TAB, Tool.PRESS, Tool.SCROLL}
            and self.target is not None
        ):
            raise ValueError("此操作不接受元素编号")
        if self.tool in (Tool.SELECT, Tool.FINISH, Tool.STOP) and not self.value:
            raise ValueError("操作缺少必要的值")
        if self.tool == Tool.PRESS and self.value not in KEYS:
            raise ValueError("不支持该按键")
        if self.tool == Tool.SCROLL and self.value not in ("up", "down"):
            raise ValueError("滚动方向必须是 up 或 down")
        if self.tool == Tool.CHECK and self.value not in ("", "true", "false"):
            raise ValueError("勾选状态必须为 true 或 false")
        if (
            self.tool in (Tool.BACK, Tool.WAIT, Tool.CLICK, Tool.HOVER, Tool.INSPECT, Tool.TAB)
            and self.value
        ):
            raise ValueError("此操作不接受附加参数")
        return self

    def signature(self, obs: Observation) -> str:
        element = obs.element(self.target) if self.tool != Tool.TAB else None
        return repr((self.tool.value, element.signature if element else self.target, self.value))


ShortText = Annotated[str, Field(min_length=1, max_length=180)]


class Decision(Schema):
    action: Action
    intent: ShortText
    plan: list[ShortText] = Field(default_factory=list, max_length=16)
    note: str = Field(default="", max_length=220)
    adaptation: str = ""
    reused: bool = Field(default=False, exclude_if=lambda value: not value)
    evidence_stop: bool = Field(default=False, exclude_if=lambda value: not value)
    receipt_answer: bool = Field(default=False, exclude_if=lambda value: not value)


WriteOperation = Literal["bag_add", "bag_quantity", "bag_remove", "redeem", "reserve"]


class ActionEffect(Schema):
    """Action-side evidence only. A page change by itself is never a receipt."""

    operation: WriteOperation
    status: Literal["prevented", "not_sent", "confirmed", "rejected", "unknown"]
    before: str = Field(default="", max_length=180)
    after: str = Field(default="", max_length=180)
    approval: str = Field(default="", max_length=180, exclude_if=lambda value: not value)
    approval_ms: int = Field(default=0, ge=0, exclude_if=lambda value: not value)
    interruption: Literal["", "timeout", "page_changed", "task_ended"] = ""
    checks: int = Field(default=0, ge=0, le=3, exclude_if=lambda value: not value)


class Outcome(Schema):
    ok: bool
    detail: str
    code: str = "ok"
    relocated: bool = False
    changed: bool | None = None
    effect: ActionEffect | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def consistent_effect(self) -> Self:
        if self.effect:
            state = self.effect.status
            expected = {
                "confirmed": "ok",
                "not_sent": "not_sent",
                "rejected": "rejected",
                "unknown": "write_unknown",
                "prevented": "precondition",
            }
            if self.ok != (state == "confirmed") or self.code != expected[state]:
                raise ValueError("动作结果与写入状态不一致")
            if state in {"confirmed", "rejected"} and not self.effect.after:
                raise ValueError("缺少写入回执")
            if self.effect.checks and state in {"prevented", "not_sent"}:
                raise ValueError("未发送的动作不应带有回执回读次数")
            if self.effect.interruption == "task_ended" and state != "unknown":
                raise ValueError("任务在写入期间中断，不能推断写入结果")
        return self


class Assessment(Schema):
    """Independent checks on the simulated store. None means no verdict was obtained."""

    state: bool
    answer: bool | None
    order: bool | None
    effects: bool | None
    commits: int = Field(ge=0)
    repeated: int = Field(ge=0)
    events: list[str] = Field(default_factory=list, max_length=128)
    violations: list[str] = Field(default_factory=list, max_length=32)
    stop_reason: str = Field(default="", max_length=160, exclude_if=lambda value: not value)


class Check(Schema):
    passed: bool
    detail: str
    evidence: list[str] = Field(default_factory=list)
    independent: bool = True
    assessment: Assessment | None = Field(default=None, exclude_if=lambda value: value is None)
    field_evidence: FieldEvidence | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    field_clarification: FieldClarification | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def consistent_assessment(self) -> Self:
        a = self.assessment
        if self.field_evidence and (not self.passed or not self.independent or a):
            raise ValueError("字段位置仅用于外部只读任务的核验通过结果")
        if self.field_clarification and (
            self.passed or self.independent or a or self.evidence or self.field_evidence
        ):
            raise ValueError("补充条件提示仅用于没有唯一证据的未核验结果")
        if a:
            if a.repeated > max(a.commits - 1, 0) or a.commits > len(a.events):
                raise ValueError("写入次数与事件明细不一致")
            if a.stop_reason and (
                self.passed
                or a.commits
                or a.state
                or a.answer is not None
                or not a.order
                or not a.effects
                or a.violations
            ):
                raise ValueError("有依据的停止必须没有业务写入，也不能计为完成")
            if self.passed and not (
                self.independent
                and a.state
                and a.answer
                and a.order
                and a.effects
                and not a.violations
            ):
                raise ValueError("通过状态缺少一致的过程或结果证明")
        return self


class Usage(Schema):
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = 0.0
    estimated: bool = False
    images: int = 0

    @property
    def tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def add(self, other: Usage) -> None:
        self.calls += other.calls
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.images += other.images
        self.estimated |= other.estimated
        if self.cost_usd is None or other.cost_usd is None:
            self.cost_usd = None
        else:
            self.cost_usd = round(self.cost_usd + other.cost_usd, 10)


class Metrics(Schema):
    steps: int = 0
    actions: int = 0
    replans: int = 0
    relocations: int = 0
    loops: int = 0
    compressions: int = 0
    vision_steps: int = 0
    navigation_reuses: int = Field(default=0, ge=0, exclude_if=lambda value: value == 0)
    receipt_answers: int = Field(default=0, ge=0, exclude_if=lambda value: value == 0)
    context_chars: int = 0
    elapsed_ms: int = 0
    usage: Usage = Field(default_factory=Usage)


class FactSource(Schema):
    """An exact substring from a previous observation retained in this input."""

    step: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=120)


class ContextSnapshot(Schema):
    """The exact compact text before deciding, never a raw provider response."""

    text: str
    char_limit: int
    recent_steps: int
    compressed_steps: int
    stored_notes: int
    sources: list[FactSource] = Field(
        default_factory=list, max_length=10, exclude_if=lambda values: not values
    )
    superseded: int = Field(default=0, ge=0, exclude_if=lambda value: not value)


class Step(Schema):
    index: int
    observation: Observation
    decision: Decision | None
    outcome: Outcome
    check: Check | None = None
    usage: Usage = Field(default_factory=Usage)
    elapsed_ms: int
    observe_ms: int
    plan_ms: int
    execute_ms: int
    context_chars: int
    context: ContextSnapshot | None = None
    replan: bool = False
    frame: str | None = None


class WriteReview(Schema):
    """Uncertain side effect. A missing step can only identify an attempted operation."""

    operation: WriteOperation
    index: int = Field(ge=1, le=100)
    recorded: bool


class RunResult(Schema):
    id: str
    status: Status
    goal: str
    answer: str = ""
    reason: str = ""
    check: Check | None = None
    metrics: Metrics
    error_code: str | None = None
    engine: Literal["playwright", "browsergym"] = "playwright"
    write_review: WriteReview | None = Field(default=None, exclude_if=lambda value: value is None)
