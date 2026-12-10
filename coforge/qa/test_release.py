"""Boot the deployment entry point twice against the same temporary disk."""
from contextlib import contextmanager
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
           "COFORGE_ALLOWED_HOSTS": "localhost", "COFORGE_SIGNUP_CODE": "synthetic-release-test",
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
            "name": "Release QA", "email": "qa@example.test", "password": "synthetic-passphrase",
            "signup_code": "synthetic-release-test"}).raise_for_status()
        headers = {"Authorization": "Bearer " + account.json()["token"]}
        project = client.post("/api/workspaces", headers=headers, json={"name": "Restart check"}).raise_for_status().json()
    with team_server(tmp_path) as client:
        projects = client.get("/api/workspaces", headers=headers).raise_for_status().json()
        assert [p["id"] for p in projects] == [project["id"]]
