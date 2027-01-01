"""Run-local extractive facts. Source revisions replace old values, not other entities."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from urllib.parse import urlsplit

from webpilot.models import FactSource, Observation

COUPON_GOAL = re.compile(r"优惠码|折扣码|满减码|coupon code", re.I)
_COUPON = re.compile(
    r"(?:优惠码|折扣码|满减码|coupon code)\s*[:：]?\s*([a-z0-9][a-z0-9-]{3,19})(?![a-z0-9-])",
    re.I,
)
_MEASURE = re.compile(
    r"(净重|重量|容量|长度|时长|weight|length)\s*[:：]?\s*"
    r"(\d+(?:\.\d+)?\s*(?:克|千克|分钟|kg|g|ml|cm|mm))\b",
    re.I,
)
_INVALID = re.compile(r"(?:已|已经)?(?:失效|过期|无效|作废|停用)|invalid|expired", re.I)
_REJECTED = re.compile(
    r"(?:优惠码|折扣码|满减码)\s*(?:已经|已)?(?:无效|失效|过期|作废|停用|撤回)"
    r"|(?:本次优惠|优惠活动|本活动)(?:已经|已)?(?:结束|下线)"
)
_OFFER = re.compile(r"满\s*(\d{1,7})\s*元减\s*(\d{1,7})\s*元")


@dataclass(frozen=True, slots=True)
class Fact:
    text: str
    source: str
    entity: str
    step: int
    field: str = ""
    value: str = ""
    terms: tuple[int, int] | None = None
    quote: str = ""

    @property
    def key(self) -> tuple[str, str, str]:
        return self.source, self.entity, self.field


@dataclass(frozen=True, slots=True)
class Coupon:
    value: str = ""
    conflict: bool = False
    expired: bool = False
    terms: tuple[int, int] | None = None


def _source(obs: Observation) -> tuple[str, str]:
    # External query strings have already been removed by the browser boundary.
    return obs.url, obs.title.split(" · ")[0][:100]


def _extract(obs: Observation, step: int) -> tuple[list[Fact], set[str]]:
    """Only explicit coupon and measurement labels establish a fresh value."""
    if obs.channels == ["vision"]:
        return [], set()
    url, entity = _source(obs)
    text = obs.text or obs.ax
    found: list[Fact] = []
    invalid: set[str] = set()
    codes = list(_COUPON.finditer(text))
    offers = _OFFER.findall(text)
    terms = None
    if len(codes) == 1 and len(offers) == 1:
        minimum, reduction = map(int, offers[0])
        if 0 < reduction <= minimum:
            terms = minimum, reduction
    for match in codes:
        value = match[1]
        if _INVALID.match(value) or _INVALID.match(text[match.end() :].lstrip(" :：，,（(")):
            invalid.add(value.casefold())
            continue
        found.append(
            Fact(f"{entity}；{match[0]}", url, entity, step, "coupon", value, terms, match[0])
        )
    # If a form rejected a code, invalidate only the value in that form, not every campaign.
    if _REJECTED.search(text):
        for field in obs.elements:
            if field.value and not field.sensitive and COUPON_GOAL.search(field.name):
                invalid.add(field.value.casefold())
    for match in _MEASURE.finditer(text):
        found.append(
            Fact(
                f"{entity}；{match[0]}",
                url,
                entity,
                step,
                match[1].lower(),
                match[2],
                quote=match[0],
            )
        )
    return found, invalid


class FactBook:
    """Bounded notes with provenance and conservative replacement on conflicting evidence."""

    def __init__(self, capacity: int, goal: str) -> None:
        self.capacity = capacity
        self.goal = goal
        self._items: list[Fact] = []
        self._expired: dict[str, int] = {}
        self._seen_codes: dict[str, int] = {}
        self.superseded = 0

    def __len__(self) -> int:
        return len(self._items)

    def __iter__(self) -> Iterator[str]:
        return (fact.text for fact in self._items)

    def __reversed__(self) -> Iterator[str]:
        return (fact.text for fact in reversed(self._items))

    def clear(self) -> None:
        self._items.clear()
        self._expired.clear()
        self._seen_codes.clear()
        self.superseded = 0

    @property
    def records(self) -> tuple[Fact, ...]:
        return tuple(self._items)

    def _priority(self, item: Fact) -> int:
        if item.field == "coupon" and (not self.goal or COUPON_GOAL.search(self.goal)):
            return 2
        if item.entity and item.entity in self.goal and item.field:
            return 2
        return int(bool(item.field))

    def _add(self, item: Fact) -> None:
        for i, previous in enumerate(self._items):
            if previous.text == item.text and previous.source == item.source:
                if item.quote or not previous.quote:
                    self._items[i] = item
                return
        self._items.append(item)
        if len(self._items) > self.capacity:
            # Retain goal-related values even across a long detour. Evict oldest among equals.
            self._items.remove(min(self._items, key=self._priority))

    def _current(self, obs: Observation, found: list[Fact], invalid: set[str]) -> list[Fact]:
        origin = urlsplit(obs.url).netloc
        keys = {f.key for f in found}
        values = {(f.key, f.value, f.terms) for f in found}
        return [
            f
            for f in self._items
            if not (
                (f.key in keys and (f.key, f.value, f.terms) not in values)
                or (
                    f.field == "coupon"
                    and f.source == obs.url
                    and _REJECTED.search(obs.text or obs.ax)
                )
                or (
                    f.field == "coupon"
                    and f.value.casefold() in invalid
                    and urlsplit(f.source).netloc == origin
                )
            )
        ]

    def observe(self, obs: Observation, step: int, note: str = "") -> None:
        if obs.channels == ["vision"]:
            return
        found, invalid = _extract(obs, step)
        for value in sorted(invalid | {f.value.casefold() for f in found if f.field == "coupon"}):
            if re.fullmatch("[a-z0-9-]{4,20}", value):
                self._seen_codes[value] = step
        while len(self._seen_codes) > self.capacity * 2:
            del self._seen_codes[min(self._seen_codes, key=self._seen_codes.__getitem__)]
        current = self._current(obs, found, invalid)
        self.superseded += len(self._items) - len(current)
        self._items = current
        origin = urlsplit(obs.url).netloc
        if invalid or _REJECTED.search(obs.text or obs.ax):
            self._expired[origin] = step
            if len(self._expired) > self.capacity:
                del self._expired[min(self._expired, key=self._expired.__getitem__)]
        for fact in found:
            if fact.field == "coupon":
                if fact.value.casefold() in invalid:
                    continue
                self._expired.pop(origin, None)
            self._add(fact)
        if note:
            # A planner may quote the bare value as well as its labelled form.
            # Bind such copies to the same key so they expire together.
            compact = re.sub(r"\s+", "", note).casefold()
            referenced = [f for f in found if re.sub(r"\s+", "", f.value).casefold() in compact]
            if len(referenced) == 1:
                ref = referenced[0]
                if ref.value.casefold() not in invalid:
                    self._add(
                        Fact(note, ref.source, ref.entity, step, ref.field, ref.value, ref.terms)
                    )
            elif (
                not referenced
                and not any(code in compact for code in invalid | self._seen_codes.keys())
                and not _REJECTED.search(obs.text or obs.ax)
            ):
                url, entity = _source(obs)
                self._add(Fact(note, url, entity, step))

    def _visible_records(self, obs: Observation) -> list[Fact]:
        """Filter replaced values before the current turn, even before remember()."""
        if obs.channels == ["vision"]:
            return []
        found, invalid = _extract(obs, 0)
        return [
            f
            for f in self._current(obs, found, invalid)
            if f.field != "coupon" or urlsplit(f.source).netloc == urlsplit(obs.url).netloc
        ]

    def visible(self, obs: Observation) -> list[str]:
        return [f.text for f in self._visible_records(obs)]

    def sources(self, obs: Observation, context: str) -> list[FactSource]:
        """Only attribute complete, literal excerpts that survived the prompt budget."""
        references: list[FactSource] = []
        for fact in reversed(self._visible_records(obs)):
            if fact.quote and len(fact.quote) <= 120 and fact.text in context:
                references.append(FactSource(step=fact.step, quote=fact.quote))
                if len(references) >= 10:
                    break
        return references

    def history_filter(self, obs: Observation) -> Callable[[str], str]:
        """Don't teach a revoked code again through old fill actions or plans.

        The current page and archived steps are never rewritten.
        """
        if not self._seen_codes:
            return str
        found, invalid = _extract(obs, 0)
        active = {
            f.value.casefold()
            for f in (*self._current(obs, found, invalid), *found)
            if obs.channels != ["vision"]
            and f.field == "coupon"
            and f.value.casefold() not in invalid
            and urlsplit(f.source).netloc == urlsplit(obs.url).netloc
        }
        inactive = self._seen_codes.keys() - active
        if inactive:
            pattern = "|".join(map(re.escape, sorted(inactive, key=len, reverse=True)))
            hide = re.compile(rf"(?<![a-z0-9-])(?:{pattern})(?![a-z0-9-])", re.I)
            return lambda text: hide.sub("〔旧码已隐藏〕", text)
        return str

    def coupon(self, obs: Observation) -> Coupon:
        if obs.channels == ["vision"]:
            return Coupon()
        found, invalid = _extract(obs, 0)
        current = self._current(obs, found, invalid)
        codes = {
            (f.value, f.terms)
            for f in (*current, *found)
            if f.field == "coupon"
            and f.value.casefold() not in invalid
            and urlsplit(f.source).netloc == urlsplit(obs.url).netloc
        }
        if len(codes) == 1:
            code, terms = next(iter(codes))
            return Coupon(code, terms=terms)
        return Coupon(
            conflict=len(codes) > 1,
            expired=bool(
                invalid
                or urlsplit(obs.url).netloc in self._expired
                or _REJECTED.search(obs.text or obs.ax)
            ),
        )
