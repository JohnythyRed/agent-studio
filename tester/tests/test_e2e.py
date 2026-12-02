"""End to end: a real Agent Studio process (temp data, demo model) tested by the tester CLI."""

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def studio():
    port = free_port()
    env = {**os.environ, "AGENT_STUDIO_DATA_DIR": tempfile.mkdtemp(prefix="studio-e2e-")}
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(200):
        try:
            if httpx.get(f"{base}/api/health").status_code == 200:
                break
        except httpx.HTTPError:
            time.sleep(0.1)
    with httpx.Client(base_url=base) as c:
        assert c.post("/api/auth/setup", json={"password": "e2e-password"}).status_code == 200
        # The tests run in a separate (untrusted) building, reached through its address /b/<slug>.
        b = c.post("/api/alpha/buildings", json={"name": "E2E"}).json()
        token = c.post(f"{b['prefix']}/api/me/tokens", json={"name": "e2e"}).json()["token"]
    yield base + b["prefix"], token
    proc.terminate()
    proc.wait()


def test_all_groups_pass(studio, tmp_path):
    base, token = studio
    port = free_port()
    env = {**os.environ, "TESTER_DATA_DIR": str(tmp_path)}
    cmd = [sys.executable, "-m", "tester.cli", "--target", base, "--token", token, "--serve", "--port", str(port)]
    cmd += ["--callback", f"http://127.0.0.1:{port}"]
    result = subprocess.run(cmd, cwd=ROOT / "tester", env=env, capture_output=True, text=True, timeout=600)
    print(result.stdout[-4000:])
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-2000:]
    assert " 0 failed, 0 errors" in result.stdout
