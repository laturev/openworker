"""The EcomClaw browser layer: engine choice, launch arguments, snapshot format, and the
ego bridge. The real-browser smoke test is opt-in (ECOMCLAW_BROWSER_SMOKE=1): CI has no
desktop browser, and a test that launches one must not be the thing that decides a build.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from coworker.ecom.browser import engine, ego, snapshot


# -- engine ---------------------------------------------------------------------------------


def _fake_browser(tmp_path):
    path = tmp_path / "Google Chrome.app/Contents/MacOS/Google Chrome"
    path.parent.mkdir(parents=True)
    path.write_text("")
    return path


def test_a_system_browser_is_found_when_nothing_is_bundled(tmp_path, monkeypatch):
    path = _fake_browser(tmp_path)
    monkeypatch.setattr(engine, "candidates", lambda: iter([engine.Engine("Google Chrome", path)]))
    monkeypatch.setattr(engine, "bundled", lambda pw=None: None)
    monkeypatch.delenv("ECOMCLAW_BROWSER_ENGINE", raising=False)
    found = engine.resolve()
    assert found.name == "Google Chrome" and found.executable == path


def test_the_bundled_build_wins_when_the_platform_allows_it(tmp_path, monkeypatch):
    bundled_path = tmp_path / "Chromium.app/Contents/MacOS/Chromium"
    bundled_path.parent.mkdir(parents=True)
    bundled_path.write_text("")
    system = _fake_browser(tmp_path)
    monkeypatch.setattr(engine, "bundled", lambda pw=None: engine.Engine("bundled", bundled_path, bundled=True))
    monkeypatch.setattr(engine, "candidates", lambda: iter([engine.Engine("Google Chrome", system)]))
    assert engine.resolve().bundled is True
    assert engine.resolve(prefer="system").name == "Google Chrome"


def test_an_explicit_engine_wins_and_a_bad_path_fails_loudly(tmp_path, monkeypatch):
    binary = tmp_path / "chromium"
    binary.write_text("")
    monkeypatch.setenv("ECOMCLAW_BROWSER_ENGINE", str(binary))
    assert engine.resolve().executable == binary
    monkeypatch.setenv("ECOMCLAW_BROWSER_ENGINE", str(tmp_path / "missing"))
    with pytest.raises(RuntimeError):
        engine.resolve()


def test_launch_arguments_are_the_cdp_contract(tmp_path, monkeypatch):
    binary = tmp_path / "Chromium.app/Contents/MacOS/Chromium"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    found = engine.Engine("Chromium", binary)
    argv = engine.launch_argv(found, tmp_path / "profile", 9222, headless=True)
    joined = " ".join(argv)
    assert "--remote-debugging-port=9222" in joined
    assert f"--user-data-dir={tmp_path / 'profile'}" in joined
    assert "--headless=new" in joined
    assert argv[-1] == "about:blank"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS opens the .app bundle")
def test_macos_launches_through_open_so_the_browser_leaves_the_agent_sandbox(tmp_path):
    binary = tmp_path / "Edge.app/Contents/MacOS/Microsoft Edge"
    binary.parent.mkdir(parents=True)
    binary.write_text("")
    found = engine.Engine("Microsoft Edge", binary)
    argv = engine.launch_argv(found, tmp_path / "profile", 9222)
    assert argv[:4] == ["open", "-n", "-a", str(tmp_path / "Edge.app")]
    assert "--args" in argv


def test_a_free_port_is_free():
    port = engine.free_port()
    assert 1024 < port < 65536


def test_profiles_are_one_directory_per_role(tmp_path):
    assert engine.profile_dir("supplier", tmp_path) == tmp_path / "supplier"
    assert engine.profile_dir("store/pdd 1", tmp_path) == tmp_path / "store-pdd-1"


# -- snapshot -------------------------------------------------------------------------------


def test_a_snapshot_reads_like_a_list_of_things_you_can_touch():
    text = snapshot.format_snapshot(
        {
            "url": "https://example.com/",
            "title": "Example",
            "nodes": [
                {"ref": "e1", "role": "link", "name": "Home", "tag": "a", "type": "", "value": ""},
                {"ref": "e2", "role": "textbox", "name": "Search", "tag": "input", "type": "text", "value": "shoes"},
            ],
        }
    )
    assert text.splitlines() == [
        "url: https://example.com/",
        "title: Example",
        "[e1] link 'Home'",
        "[e2] textbox 'Search' type=text value='shoes'",
    ]


def test_an_empty_page_says_so():
    text = snapshot.format_snapshot({"url": "about:blank", "title": "", "nodes": []})
    assert "(no actionable elements found)" in text


def test_refs_and_selectors_are_told_apart():
    assert snapshot.selector_for("e12") == '[data-ecom-ref="e12"]'
    assert snapshot.selector_for("@e12") == '[data-ecom-ref="e12"]'
    assert snapshot.selector_for("ref=e12") == '[data-ecom-ref="e12"]'
    assert snapshot.selector_for("button.submit") == "button.submit"


# -- ego bridge -----------------------------------------------------------------------------


def test_ego_reports_when_it_is_missing(monkeypatch):
    monkeypatch.setattr(ego, "available", lambda: False)
    with pytest.raises(RuntimeError, match="not installed"):
        ego.run("console.log(1)")


def test_ego_runs_one_script_and_parses_the_last_json_line(monkeypatch):
    calls = {}

    class Result:
        returncode = 0
        stdout = 'noise\n{"space": 7}\n'
        stderr = ""

    def fake_run(argv, **kwargs):
        calls["argv"] = argv
        return Result()

    monkeypatch.setattr(ego, "available", lambda: True)
    monkeypatch.setattr(ego.subprocess, "run", fake_run)
    assert ego.run_json("console.log(1)") == {"space": 7}
    assert calls["argv"][:3] == ["ego-browser", "nodejs", "-e"]


def test_ego_preamble_claims_a_new_space_or_resumes_one():
    fresh = ego.script_preamble()
    assert "taskSpace" in fresh and "claimTaskSpace" not in fresh
    resumed = ego.script_preamble(7)
    assert "claimTaskSpace(7)" in resumed and "takeOverTaskSpace(7)" in resumed
