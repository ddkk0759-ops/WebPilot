"""A real browser supplies the panel layout. No task generator is needed."""

from types import SimpleNamespace

import pytest

from webpilot.eval.gym_worker import _READ_DOM, observation
from webpilot.models import Mode

pytestmark = pytest.mark.browser

HTML = """
<ul role="tablist">
<li role="tab" bid="a" aria-selected="true" aria-controls="one"><a bid="b" href="#one">First</a></li>
<li role="tab" bid="c" aria-selected="false" aria-controls="two"><a bid="d" href="#two">Second</a></li>
</ul>
<div id="one" role="tabpanel" aria-hidden="false"><a bid="e" href="#item">Visible</a></div>
<div id="two" role="tabpanel" hidden aria-hidden="true"><a bid="f" href="#other">Hidden token</a></div>
"""


async def test_deduplicate_only_confirmed_anchors_and_leave_ax_and_vision_alone(browser):
    page = await browser.new_page()
    await page.set_content(HTML)
    dom = await page.evaluate(_READ_DOM)
    assert "Hidden token" not in repr(dom)
    assert dom["panels"]["aliases"] == ["b", "d"]
    assert [link["bid"] for link in dom["panels"]["links"]] == ["e"]
    roles = [
        {
            "browsergym_id": item["bid"],
            "role": {"value": item["role"]},
            "name": {"value": item["name"]},
        }
        for item in dom["nodes"]
    ]
    raw = {
        "axtree_object": {"nodes": roles},
        "extra_element_properties": {
            key: {"bbox": [52, 21 * i, 60, 20]} for i, key in enumerate("abcde")
        },
        "screenshot": SimpleNamespace(shape=(360, 640, 3)),
    }
    for mode in Mode:
        obs = observation(raw, dom, "sample", mode)
        assert "Hidden token" not in repr(obs)
        if mode in {Mode.AX, Mode.VISION}:
            assert len(obs.elements) == 5 and all(e.panel_active is None for e in obs.elements)
        else:
            assert [e.ref for e in obs.elements] == ["a", "c", "e"]
            assert [e.panel_active for e in obs.elements] == [True, False, None]
    for i in [0, 4]:
        old = roles[i]["name"]["value"]
        roles[i]["name"]["value"] = "New"
        assert len(observation(raw, dom, "sample", Mode.AUTO).elements) == 5
        roles[i]["name"]["value"] = old
    del raw["extra_element_properties"]["e"]
    assert all(e.panel_active is None for e in observation(raw, dom, "sample", Mode.DOM).elements)


async def test_conflicting_controls_and_unmarked_links_disable_the_hint(browser):
    page = await browser.new_page()
    for markup in [
        HTML.replace('href="#two"', 'href="#one"'),
        HTML.replace("Second", "First"),
        HTML.replace('bid="b"', 'bid="a"'),
        HTML.replace('bid="a"', 'bid="a" aria-expanded="false"'),
        HTML.replace('aria-selected="false"', 'aria-selected="true"'),
        HTML.replace('aria-hidden="true"', 'aria-hidden="false"'),
        HTML.replace(" hidden ", " "),
        HTML.replace("tablist", "list"),
        HTML.replace('bid="e"', 'bid="e" aria-disabled="true"'),
        HTML.replace("Visible", 'Visible</a><a href="#new">New'),
        HTML + '<a bid="g" href="#">Elsewhere</a>',
        HTML + '<div id="one"></div>',
        HTML + '<div role="status" aria-busy="true"></div>',
    ]:
        await page.set_content(markup)
        assert (await page.evaluate(_READ_DOM))["panels"] is None, markup
