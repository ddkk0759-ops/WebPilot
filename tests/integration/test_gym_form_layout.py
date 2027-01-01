"""Render benign and ambiguous form layouts without consulting any reward code."""

from types import SimpleNamespace

import pytest

from webpilot.agent.transcription import transcription
from webpilot.eval.gym_worker import _READ_DOM, observation
from webpilot.models import Mode

pytestmark = pytest.mark.browser

START = (
    "<table>"
    "<tr><td>Rail</td><td>B7</td></tr>"
    "<tr><td>Road</td><td>D2</td></tr></table>"
    "<div><label>Road:</label><input type='text' bid='a' id='a'></div>"
    "<div><label>Rail:</label><input type='text' bid='b' id='b'></div>"
    "<button bid='c'>Submit</button>"
)
GOAL = "Copy the corresponding value for each label into the form and submit."


async def test_adjacent_labels_are_a_visible_layout_hint_not_an_ax_name(browser):
    page = await browser.new_page()
    await page.set_content(START)
    dom = await page.evaluate(_READ_DOM)
    first, second, _ = dom["nodes"]
    assert first["name"] == second["name"] == ""
    assert (first["adjacent"], second["adjacent"], dom["formRows"]) == ("Road", "Rail", 2)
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
            key: {"bbox": [52, 21 * i, 60, 20]} for i, key in enumerate("abc")
        },
        "screenshot": SimpleNamespace(shape=(360, 640, 3)),
    }
    for mode in Mode:
        obs = observation(raw, dom, "sample", mode)
        obs.channels = ["dom", "ax"] if mode == Mode.AUTO else [mode.value]
        assert "textbox Road" not in obs.ax
        if mode in {Mode.AX, Mode.VISION}:
            assert obs.form_rows == 0 and all(not e.name for e in obs.elements[:2])
            assert transcription(GOAL, obs) is None
        else:
            assert obs.elements[0].name == "Road"
            assert "推断" in obs.elements[0].context
            if mode != Mode.FUSION:
                assert transcription(GOAL, obs).pending().value == "D2"
    roles[0]["name"]["value"] = "Official"
    active = observation(raw, dom, "sample", Mode.AUTO)
    assert active.elements[0].name == "Official"
    assert not active.elements[0].context
    await page.close()


async def test_unrelated_hidden_and_displaced_labels_are_not_attached(browser):
    page = await browser.new_page()
    for markup in (
        "<label for='b'>Road:</label>",
        "<label hidden>Road:</label>",
        "<label aria-hidden='true'>Road:</label>",
        "<label style='opacity:0'>Road:</label>",
        "<label style='position:relative;top:50px'>Road:</label>",
        "<label>Road:</label><label>Rail:</label>",
        "Rail <label>Road:</label>",
        "<label>Road:</label><input>",
        "<label><a href='#'>Road:</a></label>",
        "<label>Road:</label><span>Rail:</span>",
    ):
        await page.set_content(START.replace("<label>Road:</label>", markup))
        dom = await page.evaluate(_READ_DOM)
        assert not dom["nodes"][0]["adjacent"], markup
    await page.set_content(START.replace("id='a'", "id='a' aria-label='Rail'"))
    assert not (await page.evaluate(_READ_DOM))["nodes"][0]["adjacent"]
    await page.set_content(START.replace("<label>Road:", "<label for='a'>Road:"))
    native = (await page.evaluate(_READ_DOM))["nodes"][0]
    assert native["name"] == "Road:" and native["nativeLabel"] and not native["adjacent"]
    await page.close()


async def test_attest_only_a_single_visible_plain_table(browser):
    page = await browser.new_page()
    for markup in (
        START.replace(">D2<", " colspan='2'>D2<"),
        START.replace(">D2<", " style='position:relative;top:68px'>D2<"),
        START.replace(">D2<", " aria-hidden='true'>D2<"),
        START.replace(">D2<", "><a href='#'>D2</a><"),
        START.replace(">D2<", "><"),
        START.replace("<tr>", "<tr hidden>", 1),
        START.replace("<tr>", "<tr style='opacity:0'>", 1),
        START + "<table hidden><tr><td>Another</td></tr></table>",
        START + "<div aria-busy='true'></div>",
        START + "<dialog open>Confirm</dialog>",
        START + "<div style='position:fixed;inset:0;z-index:3'>Loading</div>",
    ):
        await page.set_content(markup)
        assert not (await page.evaluate(_READ_DOM))["formRows"], markup[:150]
    await page.close()
