"""Boot the deployment entry point twice against the same temporary disk."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import socket
import subprocess
import time

import httpx

ROOT = Path(__file__).resolve().parents[1]


@contextmanager
def team_server(directory):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {"PATH": os.environ["PATH"], "HOME": str(directory), "COFORGE_PORT": str(port),
           "COFORGE_ALLOWED_HOSTS": "localhost",
           "DATABASE_PATH": str(directory / "team.db")}
    process = subprocess.Popen(["bash", "scripts/serve.sh"], cwd=ROOT, env=env)
    try:
        with httpx.Client(base_url=f"http://localhost:{port}", trust_env=False, timeout=3) as client:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                assert process.poll() is None, "The release server exited before readiness"
                try:
                    if client.get("/api/ready").status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                time.sleep(0.05)
            else:
                raise AssertionError("The release server did not become ready")
            yield client
    finally:
        process.terminate()
        process.wait(timeout=5)


def test_release_serves_the_site_and_preserves_the_project_on_restart(tmp_path):
    with team_server(tmp_path) as client:
        assert 'id="root"' in client.get("/").raise_for_status().text
        assert client.get("/api/auth/config").json()["mode"] == "accounts"
        assert client.get("/api/workspaces").status_code == 401
        account = client.post("/api/auth/register", json={
            "name": "Release QA", "email": "qa@example.test", "password": "synthetic-passphrase"}).raise_for_status()
        headers = {"Authorization": "Bearer " + account.json()["token"]}
        project = client.post("/api/workspaces", headers=headers, json={"name": "Restart check"}).raise_for_status().json()
    with team_server(tmp_path) as client:
        projects = client.get("/api/workspaces", headers=headers).raise_for_status().json()
        assert [p["id"] for p in projects] == [project["id"]]


def test_sign_up_and_invitation_from_the_website(tmp_path):
    from urllib.parse import urlsplit
    from playwright.sync_api import expect, sync_playwright

    # A fresh deployment process has the production routes, its own database,
    # and a temporary HOME. No demo router, existing accounts or local chats.
    with team_server(tmp_path) as client, sync_playwright() as driver:
        url = str(client.base_url).rstrip("/")
        owner = client.post("/api/auth/register", json={
            "name": "Fixture owner", "email": "owner@example.test", "password": "synthetic-password"}).raise_for_status().json()
        headers = {"Authorization": "Bearer " + owner["token"]}
        project = client.post("/api/workspaces", headers=headers, json={"name": "Invited project"}).raise_for_status().json()
        private = client.post("/api/workspaces", headers=headers, json={"name": "Owner-only project"}).raise_for_status().json()
        private_chat = client.post(f"/api/workspaces/{private['id']}/conversations/import", headers=headers, json={
            "title": "Private fixture chat", "share_with_project": True, "provider": "other",
            "export_json": json.dumps([{"role": "user", "content": "Only the original project can see this."}]),
        }).raise_for_status().json()
        invite = client.post(f"/api/workspaces/{project['id']}/invites", headers=headers).raise_for_status().json()

        browser = driver.chromium.launch(channel="chrome")
        page = browser.new_page()
        page.goto(url)
        expect(page.get_by_role("heading", name="Sign in")).to_be_visible()
        page.get_by_role("button", name="Sign up", exact=True).click()
        page.get_by_label("Name", exact=True).fill("Independent account")
        page.get_by_label("Email", exact=True).fill("independent@example.test")
        page.get_by_label("Password", exact=True).fill("synthetic-passphrase")
        expect(page.locator("form input")).to_have_count(3)
        with page.expect_request(lambda request: urlsplit(request.url).path == "/api/auth/register") as registration:
            page.get_by_role("button", name="Create account").click()
        assert set(registration.value.post_data_json) == {"name", "email", "password"}
        expect(page.get_by_role("heading", name="Projects", exact=True)).to_be_visible()
        expect(page.get_by_text("No projects yet.", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name=private["name"])).to_have_count(0)
        independent = {"Authorization": "Bearer " + page.evaluate("sessionStorage.getItem('context-token')")}
        assert client.get("/api/workspaces", headers=independent).raise_for_status().json() == []
        assert client.get(f"/api/workspaces/{private['id']}/members", headers=independent).status_code == 403
        assert client.get(f"/api/conversations/{private_chat['id']}", headers=independent).status_code == 403
        page.get_by_role("button", name="Sign out").click()
        page.get_by_label("Email").fill("independent@example.test")
        page.get_by_label("Password").fill("synthetic-passphrase")
        page.get_by_role("button", name="Sign in", exact=True).click()
        expect(page.get_by_text("No projects yet.", exact=False)).to_be_visible()

        guest = browser.new_page()
        posted = []
        guest.on("request", lambda request: posted.append(urlsplit(request.url).path) if request.method == "POST" else None)
        guest.goto(url + invite["link"])
        expect(guest.get_by_role("heading", name="Sign up", exact=True)).to_be_visible()
        expect(guest.locator("form input")).to_have_count(3)
        guest.get_by_label("Name", exact=True).fill("Invited account")
        guest.get_by_label("Email", exact=True).fill("invited@example.test")
        guest.get_by_label("Password", exact=True).fill("synthetic-passphrase")
        guest.get_by_role("button", name="Create account").click()
        expect(guest.get_by_role("heading", name=project["name"], exact=True)).to_be_visible()
        assert urlsplit(guest.url).fragment == "project/" + project["id"]
        assert invite["code"] not in guest.url
        guest.reload()
        expect(guest.get_by_role("heading", name=project["name"], exact=True)).to_be_visible()
        assert posted.count("/api/auth/register") == 1 and "/api/invites/accept" not in posted
        assert client.get(f"/api/workspaces/{project['id']}/invites", headers=headers).json()[0]["used_by"]
        guest_headers = {"Authorization": "Bearer " + guest.evaluate("sessionStorage.getItem('context-token')")}
        visible = client.get("/api/workspaces", headers=guest_headers).raise_for_status().json()
        assert [row["id"] for row in visible] == [project["id"]]
        assert client.get(f"/api/workspaces/{private['id']}/members", headers=guest_headers).status_code == 403
        guest.get_by_role("button", name="Sign out").click()
        expect(guest.get_by_role("heading", name="Sign in", exact=True)).to_be_visible()
        guest.get_by_label("Email").fill("invited@example.test")
        guest.get_by_label("Password").fill("synthetic-passphrase")
        guest.get_by_role("button", name="Sign in", exact=True).click()
        expect(guest.get_by_role("button", name=project["name"])).to_be_visible()
        expect(guest.get_by_role("button", name=private["name"])).to_have_count(0)
        browser.close()
