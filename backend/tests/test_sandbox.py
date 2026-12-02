import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from app import sandbox
from app.config import get_settings
from app.tools.base import ToolContext, ToolError
from app.tools.python_exec import RunCode, RunPython

SERVER = Path(__file__).resolve().parents[2] / "sandbox" / "server.py"


@pytest.fixture(scope="module")
def sandbox_socket(tmp_path_factory, client):  # client: the app has started (buildings exist)
    sock = tmp_path_factory.mktemp("sb") / "sandbox.sock"
    env = {
        **os.environ,
        "SANDBOX_SOCKET": str(sock),
        "SANDBOX_WORKSPACES": str(get_settings().workspaces_root),
        "SANDBOX_MEMORY_MB": "256",
        # The app's user (who gets the files back after a run) is whoever runs the tests.
        "SANDBOX_APP_UID": str(os.getuid()),
        "SANDBOX_APP_GID": str(os.getgid()),
    }
    proc = subprocess.Popen([sys.executable, str(SERVER)], env=env, stderr=subprocess.DEVNULL)
    for _ in range(100):
        if sock.exists():
            break
        time.sleep(0.05)
    settings = get_settings()
    settings.sandbox_socket = sock
    yield sock
    settings.sandbox_socket = None
    proc.terminate()
    proc.wait()


class FakeRoom:
    def __init__(self, config):
        self.config = config


def test_sandbox_runs_code(sandbox_socket):
    workspace = get_settings().workspaces_dir / "sandbox-room"
    workspace.mkdir(parents=True, exist_ok=True)
    ctx = ToolContext(workspace=workspace, run_id="r", agent_id="a", agent_name="Bot")
    tool = RunCode().bind(None, FakeRoom({}))
    assert "network" not in tool.parameters["properties"]

    async def scenario():
        status = await sandbox.status()
        assert status["sandbox"]["ok"] and "python" in status["sandbox"]["languages"]
        assert status["network_sandbox"] is None

        out = await tool.run(
            {"language": "python", "code": "open('out.txt','w').write('ahoj'); print(sum(range(10)))"}, ctx
        )
        assert out.startswith("exit code: 0") and "45" in out
        assert (workspace / "out.txt").read_text() == "ahoj"
        assert not list(workspace.glob("*.py"))  # the script itself is not left in the workspace

        bash = await tool.run({"language": "bash", "code": "ls; echo err >&2; exit 3"}, ctx)
        assert "exit code: 3" in bash and "out.txt" in bash and "stderr:\nerr" in bash
        if shutil.which("node"):
            node = await tool.run({"language": "node", "code": "console.log(6*7)"}, ctx)
            assert "42" in node

        slow = await tool.run({"language": "python", "code": "while True: pass", "timeout": 1}, ctx)
        assert slow.startswith("Timed out")
        hog = await tool.run({"language": "python", "code": "x = bytearray(1024**3)"}, ctx)
        assert "MemoryError" in hog

        # run_python goes through the sandbox too once it is configured.
        py = await RunPython().run({"code": "import os; print(os.environ.get('MPLBACKEND'))"}, ctx)
        assert "Agg" in py

        # Internet access needs the room's permission and the second sandbox.
        net_tool = RunCode().bind(None, FakeRoom({"sandbox": {"network": True}}))
        assert "network" in net_tool.parameters["properties"]
        with pytest.raises(ToolError, match="internet"):
            await net_tool.run({"language": "python", "code": "print(1)", "network": True}, ctx)
        plain = await tool.run({"language": "python", "code": "print(1)", "network": True}, ctx)
        assert plain.startswith("exit code: 0")  # ignored without the room's permission

        bad = sandbox._request(sandbox_socket, "POST", "/run", 5, json={"workspace": "../etc", "code": "1"})
        with pytest.raises(sandbox.SandboxError, match="Invalid workspace"):
            await bad

    asyncio.run(scenario())


def test_without_sandbox(monkeypatch):
    monkeypatch.setattr(get_settings(), "sandbox_socket", None)
    ctx = ToolContext(workspace=get_settings().workspaces_dir, run_id="r", agent_id="a", agent_name="Bot")
    with pytest.raises(ToolError, match="not set up"):
        asyncio.run(RunCode().run({"language": "python", "code": "print(1)"}, ctx))


@pytest.mark.skipif(os.getuid() != 0, reason="isolation between workspaces needs the server to run as root")
def test_workspaces_are_isolated(sandbox_socket):
    root = get_settings().workspaces_root
    a, b = root / "bld-a" / "room-a", root / "bld-b" / "room-b"
    for w in (a, b):
        w.mkdir(parents=True, exist_ok=True)

    async def run(workspace, code):
        return await sandbox.execute(workspace, "python", code, 20)

    async def scenario():
        status = await sandbox.status()
        assert status["sandbox"]["isolation"] is True
        out = await run(a, "open('secret.txt','w').write('top secret'); import os; print(os.getuid())")
        uid_a = int(out["stdout"].strip())
        probe = (
            "import os\n"
            "for path in ['../../bld-a/room-a/secret.txt', '" + str(a / "secret.txt") + "']:\n"
            "    try:\n"
            "        print('READ', open(path).read())\n"
            "    except OSError as e:\n"
            "        print('DENIED', type(e).__name__)\n"
            "for folder in ['" + str(root) + "', '" + str(root / "bld-a") + "']:\n"
            "    try:\n"
            "        print('LISTED', os.listdir(folder))\n"
            "    except OSError as e:\n"
            "        print('NOLIST', type(e).__name__)\n"
            "try:\n"
            "    os.kill(1, 0)\n"
            "except OSError as e:\n"
            "    print('NOKILL', type(e).__name__)\n"
            "print('UID', os.getuid())\n"
        )
        out = await run(b, probe)
        text = out["stdout"]
        assert "READ" not in text and text.count("DENIED") == 2, text
        assert "LISTED" not in text and text.count("NOLIST") == 2, text
        assert f"UID {uid_a}" not in text and "UID 0" not in text
        # Its own files still work, and again under the same user.
        out = await run(a, "print(open('secret.txt').read())")
        assert out["stdout"].strip() == "top secret"
        # Between runs the files belong to the app again (it shows and edits them); the folder stays closed.
        assert (a / "secret.txt").stat().st_uid == os.getuid() and a.stat().st_uid == os.getuid()
        assert a.stat().st_mode & 0o077 == 0
        # Two runs at once in one room: the shorter one ending does not take the files from the longer one.
        slow = run(a, "import time; time.sleep(1.5); open('late.txt','w').write('ok'); print('WROTE')")
        quick = run(a, "print('QUICK')")
        slow_out, quick_out = await asyncio.gather(slow, quick)
        assert quick_out["stdout"].strip() == "QUICK"
        assert slow_out["stdout"].strip() == "WROTE", slow_out
        assert (a / "late.txt").stat().st_uid == os.getuid()

    asyncio.run(scenario())
