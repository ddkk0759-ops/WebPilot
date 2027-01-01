"""Checks for the independent catalog fixture. No external network or inference."""

import importlib
import json
from pathlib import Path

import httpx
import pytest
from playwright.async_api import Error

from webpilot.config import Settings
from webpilot.models import Mode, Status

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.fixture
def demo(monkeypatch):
    monkeypatch.syspath_prepend(str(SCRIPTS))
    return importlib.import_module("library_demo")


def test_same_title_different_authors_and_distinct_branch_numbers(demo):
    first = demo.Library(42)
    another = demo.Library(92)
    assert first.codes == demo.Library(42).codes
    assert first.codes != another.codes
    assert len(set(first.codes.values())) == len(demo.BOOKS) * len(demo.BRANCHES)
    assert first.results("《潮汐的背面》").count("<article>") == 2
    assert first.results("沈清岚").count("<article>") == 2
    assert "<script>" not in first.results('"><script>alert(1)</script>')
    assert first.page("/books/632/unknown", "") is None
    assert first.page("/books/9999", "") is None
    assert first.page("/elsewhere", "") is None


@pytest.mark.browser
@pytest.mark.parametrize(("index", "branch", "seed"), [(0, 0, 42), (1, 1, 19), (2, 2, 81)])
async def test_catalog_evidence_rejects_guesses_wrong_book_and_wrong_branch(
    browser, demo, index, branch, seed
):
    task = demo.Task(demo.BOOKS[index], demo.BRANCHES[branch])
    request = demo.make_request(task, seed, Mode.AUTO)
    async with demo.environment(browser, request, task) as env:
        page = env.session.page
        code = env.site.codes[task.book, task.branch]
        target = f"/books/{task.book.id}"
        wrong_book = demo.BOOKS[(index + 1) % len(demo.BOOKS)]
        wrong_branch = demo.BRANCHES[(branch + 1) % len(demo.BRANCHES)]

        async def visit(path, answer):
            await page.goto(demo.ORIGIN + path)
            obs = await env.observe(task.goal)
            return await env.verify(obs, answer)

        # The answer and receipt alone cannot substitute for looking up the record.
        assert not (await visit(target + "/" + task.branch.id, code)).passed
        assert not (await visit("/search?q=" + task.book.title, code)).passed
        assert not (await visit(f"/books/{wrong_book.id}/{task.branch.id}", code)).passed
        assert not (await visit(target, code)).passed
        assert not (await visit(target + "/" + wrong_branch.id, code)).passed
        correct = target + "/" + task.branch.id
        assert not (await visit(correct, code.lower())).passed
        assert not (await visit(correct, "索书号" + code)).passed
        accepted = await visit(correct, code)
        assert accepted.passed and accepted.independent
        assert accepted.evidence[:4] == [task.book.title, task.book.author, task.branch.name, code]
        await page.locator("dd.code").evaluate("e=>e.innerText='changed'")
        assert not (await env.verify(await env.observe(task.goal), code)).passed
        with pytest.raises(Error):
            await page.goto("https://other.webpilot.test/")
        assert env.site.denied == 1


@pytest.mark.browser
async def test_offline_catalog_never_sends_answer_to_planner_before_opening_branch(
    tmp_path, monkeypatch, demo
):
    """A mock completion service isolates what information reaches the provider."""
    task = demo.Task(demo.BOOKS[0], demo.BRANCHES[0])
    request = demo.make_request(task, 42, Mode.AUTO)
    key = demo.Library(42).codes[task.book, task.branch]
    destination = tmp_path / "library.html"
    moves = [
        ("fill", 1, task.book.title),
        ("click", 2, ""),
        ("click", 3, ""),
        ("click", 4, ""),
        ("finish", None, key),
    ]
    prompts = []

    async def scripted_reply(self, url, **kwargs):
        assert url == "http://127.0.0.1:8181/v1/chat/completions"
        prompts.append(json.dumps(kwargs["json"], ensure_ascii=False))
        tool, target, value = moves[len(prompts) - 1]
        content = {"tool": tool, "intent": "本地测试", "value": value, "target": target}
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 15},
            },
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", scripted_reply)
    result = await demo.run(request, task, Settings(), destination)
    assert result.status == Status.SUCCEEDED
    assert len(prompts) == 5
    assert key in prompts[-1] and not any(key in prompt for prompt in prompts[:-1])
    assert "林映南" in prompts[2] and "沈清岚" in prompts[2]
    view, steps = importlib.import_module("build_tour").recording(destination)
    assert view.result == result and len(steps) == 5
    with pytest.raises(ValueError, match="已存在"):
        await demo.run(request, task, Settings(), destination)


def test_paired_library_schedule_changes_only_author_in_each_pair(demo):
    study = importlib.import_module("library_study")
    schedule = study.schedule()
    assert len({case.filename for case in schedule}) == 6
    assert {case.task.branch for case in schedule} == set(demo.BRANCHES)
    for first, second in zip(schedule[::2], schedule[1::2], strict=True):
        assert first.seed == second.seed
        a, b = first.task, second.task
        assert a.branch == b.branch
        assert a.book.author != b.book.author and a.book.title == b.book.title
        assert a.goal.replace(a.book.author, b.book.author) == b.goal
        library = demo.Library(first.seed)
        assert library.codes[a.book, a.branch] != library.codes[b.book, b.branch]


@pytest.mark.browser
async def test_identical_title_search_offers_both_authors_without_call_numbers(browser, demo):
    names = []
    for book in demo.BOOKS[:2]:
        task = demo.Task(book, demo.BRANCHES[2], from_results=True)
        request = demo.make_request(task, 81, Mode.AUTO)
        assert request.start_url.startswith(demo.ORIGIN + "/search?q=")
        async with demo.environment(browser, request, task) as env:
            obs = await env.observe(request.goal)
            assert env.searched and obs.url == demo.ORIGIN + "/search"
            links = [e.name for e in obs.elements if e.name.startswith("查看馆藏")]
            names.append(links)
            assert len(links) == 2
            assert all(any(b.author in text for text in links) for b in demo.BOOKS[:2])
            assert not any(code in obs.text for code in env.site.codes.values())
            assert not (await env.verify(obs, env.site.codes[task.book, task.branch])).passed
    assert names[0] == names[1]


@pytest.mark.parametrize("fixed", [False, True])
def test_published_library_pairs_and_exact_first_frames(demo, monkeypatch, fixed):
    study = importlib.import_module("library_study")
    folder = SCRIPTS.parent / "reports" / ("library-choice" if fixed else "library")
    assert study.review(folder, fixed) == (folder / "README.md").read_text(encoding="utf-8")
    original = study.recording
    second = study.schedule(fixed)[1].filename

    def changed(file, *, allow_failure):
        view, steps = original(file, allow_failure=allow_failure)
        if file.name == second:
            if fixed:
                steps[0].frame = steps[1].frame
            else:
                view.request.seed += 1
        return view, steps

    monkeypatch.setattr(study, "recording", changed)
    with pytest.raises(ValueError, match="首帧" if fixed else "配置"):
        study.review(folder, fixed)
