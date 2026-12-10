"""Exercise the built site in Chrome with disposable accounts, chats and SQLite."""
import json
from pathlib import Path
import re
import socket
import threading
import time

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from app import answering, conversation_sources, db
from clients.local_workspace import register_local_workspace
from scripts import workspace

ROOT = Path(__file__).resolve().parents[1]
BRIEF = "The team is testing whether collaborators can read selected chats and their original messages."
DECISION = "Keep the original shared history beside the progress summary."


def model_reply(runtime, instructions, prompt, schema, name):
    # Replace only the outbound provider call. Both project queries must include
    # the messages from both accounts, even if the viewer filters the chat list.
    sources = json.loads(prompt)["sources"]
    assert len({s["conversation_id"] for s in sources}) == 2
    source = next(s for s in sources if "Keep the original shared history" in s["content"])
    citation = {"source_id": source["source_id"], "quote": source["content"]}
    if name == "coforge_project_brief":
        return json.dumps({"text": BRIEF, "citations": [citation]})
    assert name == "coforge_project_decisions"
    return json.dumps({"decisions": [{"topic": "Shared history", "decision": DECISION, "citations": [citation]}]})


@pytest.fixture
def site(tmp_path, monkeypatch):
    monkeypatch.setenv("COFORGE_AUTH", "accounts")
    monkeypatch.setenv("COFORGE_SIGNUP_CODE", "synthetic-browser-test")
    monkeypatch.delenv("COFORGE_ALLOWED_HOSTS", raising=False)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "team.db"))
    from app.main import app

    accounts = workspace._read_accounts(workspace.create_workspace(db, tmp_path))
    wid = workspace.WORKSPACE_ID
    monkeypatch.setattr(answering, "structured_request", model_reply)
    monkeypatch.setattr(app.state, "project_brief_models", {wid: answering.Runtime("openrouter", "test/fixture", "")}, raising=False)
    register_local_workspace(app, workspace_id=wid, directory=tmp_path,
                             profiles=workspace.prepare_profiles(conversation_sources, tmp_path, sample_chats=True))
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.025)
            assert server.started, "Synthetic workspace did not start"
            yield url, accounts
        finally:
            server.should_exit = True
            thread.join(timeout=5)


def sign_in_and_share(page, url, uid, account, title):
    page.goto(f"{url}/?account={uid}")
    page.get_by_label("Password").fill(account["password"])
    page.get_by_role("button", name="Sign in").click()
    page.get_by_role("button", name=re.compile("CS146S")).click()
    page.get_by_role("button", name="Connect a chat").click()
    picker = page.get_by_role("combobox", name="Choose a chat")
    option = picker.get_by_role("option", name=re.compile(title))
    expect(option).to_have_count(1)
    picker.select_option(value=option.get_attribute("value"))
    page.get_by_role("button", name="Connect this chat", exact=True).click()
    expect(page.get_by_role("button", name=title, exact=True)).to_be_visible()


def export_contents(snapshot):
    heading, project, timestamp, history = snapshot.split(b"\n", 3)
    assert timestamp.startswith(b"Exported: ")
    return heading, project, history


def test_project_from_chat_picker_to_agent(site):
    url, accounts = site
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome")
        weiwei = browser.new_page()
        sophia = browser.new_page(has_touch=True, permissions=["clipboard-read", "clipboard-write"])
        claude = "Synthetic — reviewing shared context"
        codex = "Synthetic — sharing project context"
        sign_in_and_share(weiwei, url, "weiwei", accounts["weiwei"], claude)
        switch = weiwei.get_by_role("switch", name=f"Auto-sync for {claude}")
        expect(switch).to_be_checked()
        expect(switch.locator(".cf-switch-track > span")).to_be_visible()
        switch.click()
        expect(switch).not_to_be_checked()
        sign_in_and_share(sophia, url, "sophia", accounts["sophia"], codex)
        selected_row = sophia.get_by_role("article").filter(has=sophia.get_by_role("button", name=codex, exact=True))
        remove = selected_row.get_by_role("button", name=f"Remove {codex} from project")
        expect(remove).to_be_visible()
        expect(remove).to_have_text("")
        remove_box = remove.bounding_box()
        download_box = selected_row.get_by_role("button", name=f"Download {codex} as text").bounding_box()
        assert remove_box["y"] >= download_box["y"] + download_box["height"] - 1
        assert abs(remove_box["x"] + remove_box["width"] / 2 - download_box["x"] - download_box["width"] / 2) < 2
        calendar = sophia.get_by_role("region", name="Project activity")
        today = calendar.get_by_role("gridcell", name=re.compile("2 chats updated$"))
        expect(today).to_have_count(1)
        expect(calendar.get_by_text("1 active day in the past year")).to_be_visible()
        today.focus()
        today.press("ArrowUp")
        expect(calendar.get_by_role("gridcell", selected=True)).to_have_accessible_name(re.compile("0 chats updated$"))
        calendar.get_by_role("gridcell", selected=True).press("End")
        expect(today).to_be_focused()
        peer_switch = sophia.get_by_role("switch", name=f"Auto-sync for {claude}")
        expect(peer_switch).to_be_disabled()
        expect(peer_switch).not_to_be_checked()
        expect(peer_switch.locator(".cf-switch-track > span")).to_be_visible()
        peer_row = sophia.get_by_role("article").filter(has=sophia.get_by_role("button", name=claude, exact=True))
        expect(peer_row.get_by_role("button", name=f"Remove {claude} from project")).to_have_count(0)
        sophia.get_by_role("button", name=claude, exact=True).click()
        expect(sophia.get_by_role("button", name=f"Remove {claude} from project")).to_have_count(0)
        transcript = sophia.get_by_role("region", name="Conversation transcript")
        expect(transcript).to_contain_text("check the shared project history")
        sophia.get_by_role("button", name="Back to shared chats").click()
        sophia.get_by_role("button", name=re.compile("Weiwei Wu")).click()
        sophia.get_by_role("button", name="Summarize project").click()
        expect(sophia.get_by_text(BRIEF, exact=True)).to_be_visible()
        sophia.get_by_role("button", name="Find decisions").click()
        expect(sophia.get_by_role("row").filter(has_text=DECISION)).to_be_visible()
        output = ROOT / ".qa-results"
        output.mkdir(exist_ok=True)
        sophia.screenshot(path=output / "synthetic-project.png", full_page=True)
        sophia.set_viewport_size({"width": 390, "height": 844})
        previous = calendar.locator('[data-index="363"]')
        previous.tap()
        expect(previous).to_have_attribute("aria-selected", "true")
        today.scroll_into_view_if_needed()
        today.tap()
        expect(today).to_have_attribute("aria-selected", "true")
        assert sophia.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        calendar.screenshot(path=output / "synthetic-activity-mobile.png")
        sophia.set_viewport_size({"width": 1280, "height": 720})

        with sophia.expect_download() as saved:
            sophia.get_by_role("button", name="Download project context").click()
        shared_text = saved.value.path().read_bytes()
        assert claude.encode() in shared_text and codex.encode() in shared_text
        sophia.get_by_role("button", name="Connect this computer").click()
        with sophia.expect_response(lambda r: r.url.endswith("/agent-pairings") and r.request.method == "POST") as issued:
            sophia.get_by_role("button", name="Copy setup prompt").click()
        expect(sophia.get_by_role("button", name="Copy new setup prompt")).to_be_visible()
        code = issued.value.json()["code"]
        prompt = sophia.evaluate("navigator.clipboard.readText()")
        assert code in prompt and "--enable-sharing" in prompt and f"{url}/api/agent/setup.py" in prompt
        grant = sophia.request.post(f"{url}/api/agent/pairings/redeem", data={"code": code, "device_id": "3" * 32})
        assert grant.ok
        headers = {"Authorization": "Bearer " + grant.json()["token"]}
        exported = sophia.request.get(f"{url}/api/agent/history/export", headers=headers)
        assert exported.ok
        assert export_contents(exported.body()) == export_contents(shared_text)
        sophia.get_by_role("button", name="Close dialog").click()
        sophia.get_by_role("button", name=re.compile("Everyone")).click()
        sophia.get_by_role("button", name=codex, exact=True).click()
        sophia.get_by_role("button", name=f"Remove {codex} from project", exact=True).click()
        confirm = sophia.get_by_role("dialog", name="Remove chat from project?")
        expect(confirm).to_contain_text(codex)
        confirm.get_by_role("button", name="Remove", exact=True).click()
        for page in (sophia, weiwei):
            team = page.get_by_role("region", name="Shared chats")
            expect(team.get_by_role("button", name=codex, exact=True)).to_have_count(0, timeout=10000)
            expect(team.get_by_role("button", name=claude, exact=True)).to_be_visible()
        remaining = sophia.request.get(f"{url}/api/agent/history/export", headers=headers)
        assert remaining.ok and claude.encode() in remaining.body() and codex.encode() not in remaining.body()
        browser.close()
