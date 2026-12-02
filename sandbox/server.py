"""Agent Studio code sandbox.

A tiny HTTP server on a unix socket that runs agents' code (Python, Bash, Node.js) inside a room
workspace. It is meant to run in its own container without network access, with only the
workspaces mounted (never the app's data, keys or database), and with memory/CPU/process limits
on both the container and every single execution.

POST /run  {"workspace": "<building id>/<room id>", "language": "python|bash|node", "code": "...", "timeout": 60}
        -> {"exit_code": 0, "stdout": "...", "stderr": "...", "timed_out": false, "duration": 0.12}
GET  /health -> {"ok": true, "languages": [...], "network": false}

Isolation between workspaces (when the server runs as root, as in its container): every workspace gets its own
unprivileged user (UID_BASE + n, remembered in <workspaces>/.sandbox-uids.json). For the time of a run the workspace
is owned by that user with mode 0700, the workspaces root and the building folders are 0711 (no listing), and the
code gets its own private temporary folder. After the last run of a room ends, its files go back to the app's user
(SANDBOX_APP_UID/GID), so the app can show and change them; that user's 0700 folders stay closed to other rooms'
code. Code of one room therefore cannot read, change or list another room's or
another building's files, nor signal another room's processes. Without root (development, tests as a normal user)
all code runs as the server's own user and this isolation is off – /health says so.

Configuration (environment):
  SANDBOX_SOCKET      unix socket path (default /run/sandbox/sandbox.sock)
  SANDBOX_WORKSPACES  folder with the room workspaces (default /workspaces)
  SANDBOX_UID_BASE    first user id given to workspaces (default 200000)
  SANDBOX_APP_UID/GID the app's user, who gets the files back after a run (default 1000, "studio" in the app image)
  SANDBOX_MAX_TIMEOUT, SANDBOX_MEMORY_MB, SANDBOX_MAX_OUTPUT, SANDBOX_NETWORK (informational)
"""

import fcntl
import json
import os
import re
import resource
import shutil
import signal
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path

SOCKET = Path(os.environ.get("SANDBOX_SOCKET", "/run/sandbox/sandbox.sock"))
WORKSPACES = Path(os.environ.get("SANDBOX_WORKSPACES", "/workspaces")).resolve()
UID_BASE = int(os.environ.get("SANDBOX_UID_BASE", "200000"))
UID_FILE = ".sandbox-uids.json"
APP_UID = int(os.environ.get("SANDBOX_APP_UID", "1000"))
APP_GID = int(os.environ.get("SANDBOX_APP_GID", str(APP_UID)))
MAX_TIMEOUT = int(os.environ.get("SANDBOX_MAX_TIMEOUT", "300"))
MEMORY_MB = int(os.environ.get("SANDBOX_MEMORY_MB", "1024"))
MAX_OUTPUT = int(os.environ.get("SANDBOX_MAX_OUTPUT", str(200_000)))
MAX_CODE = 500_000
NETWORK = os.environ.get("SANDBOX_NETWORK", "0") == "1"

INTERPRETERS = {
    "python": ([sys.executable, "-u"], ".py"),
    "bash": (["bash"], ".sh"),
    "node": (["node"], ".js"),
}


def available_languages() -> list[str]:
    return [lang for lang, (cmd, _) in INTERPRETERS.items() if shutil.which(cmd[0]) or os.path.isabs(cmd[0])]


def isolated() -> bool:
    return os.getuid() == 0


def uid_for(name: str) -> int:
    """The workspace's own user id (assigned once, shared by every sandbox server via a locked file)."""
    path = WORKSPACES / UID_FILE
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "r+", encoding="utf-8") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            table = json.loads(f.read() or "{}")
        except ValueError:
            table = {}
        if name not in table:
            table[name] = UID_BASE + 1 + max([v - UID_BASE for v in table.values()] or [0])
            f.seek(0)
            f.truncate()
            f.write(json.dumps(table))
            f.flush()
            os.fsync(f.fileno())
        return int(table[name])


def _prepare(workspace: Path, uid: int) -> None:
    """Only `uid` may enter the workspace; folders above it can be passed through but not listed."""
    for folder in (WORKSPACES, *[p for p in workspace.parents if WORKSPACES in p.parents]):
        os.chmod(folder, 0o711)
    _chown_tree(workspace, uid, uid)
    os.chmod(workspace, 0o700)


def _chown_tree(root: Path, uid: int, gid: int) -> None:
    for dirpath, dirs, files in os.walk(root):  # never follows symlinks
        for entry in [dirpath, *[os.path.join(dirpath, n) for n in dirs + files]]:
            try:
                st = os.lstat(entry)
                if st.st_uid != uid or st.st_gid != gid:
                    os.lchown(entry, uid, gid)
            except FileNotFoundError:
                pass


# Runs in progress per workspace: the files go back to the app only when the last one ends.
_active: dict[Path, int] = {}
_active_lock = threading.Lock()


def _enter(workspace: Path, uid: int) -> None:
    with _active_lock:
        if not _active.get(workspace):
            _prepare(workspace, uid)
        _active[workspace] = _active.get(workspace, 0) + 1


def _leave(workspace: Path) -> None:
    with _active_lock:
        _active[workspace] -= 1
        if _active[workspace] == 0:
            del _active[workspace]
            _chown_tree(workspace, APP_UID, APP_GID)  # the folder stays 0700: other rooms' code cannot enter


def _limits(address_space: bool, uid: int | None) -> None:
    """Runs in the child before exec: own process group, resource limits, unprivileged user."""
    os.setsid()
    limits = [
        (resource.RLIMIT_FSIZE, 200 * 1024 * 1024),
        (resource.RLIMIT_NPROC, 128),
        (resource.RLIMIT_NOFILE, 256),
        (resource.RLIMIT_CORE, 0),
    ]
    if address_space:  # V8 reserves far more address space than it uses: Node relies on the container limit
        limits.append((resource.RLIMIT_AS, MEMORY_MB * 1024 * 1024))
    for limit, value in limits:
        try:
            resource.setrlimit(limit, (value, value))
        except (ValueError, OSError):
            pass
    if uid is not None:
        os.setgroups([])
        os.setgid(uid)
        os.setuid(uid)


def _kill_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _clip(data: bytes) -> str:
    text = data.decode("utf-8", errors="replace")
    if len(text) > MAX_OUTPUT:
        return text[:MAX_OUTPUT] + f"\n[… truncated, {len(text) - MAX_OUTPUT} more characters]"
    return text


def run(body: dict) -> dict:
    name = str(body.get("workspace") or "")
    if not re.fullmatch(r"[\w-]{1,64}(/[\w-]{1,64})?", name):  # <building id>/<room id>
        raise ValueError("Invalid workspace")
    workspace = (WORKSPACES / name).resolve()
    if WORKSPACES not in workspace.parents:
        raise ValueError("Invalid workspace")
    if not workspace.is_dir():
        raise ValueError("Workspace not found")
    language = str(body.get("language") or "python")
    if language not in INTERPRETERS:
        raise ValueError(f"Unsupported language '{language}'")
    code = str(body.get("code") or "")
    if len(code) > MAX_CODE:
        raise ValueError("The code is too long")
    timeout = max(1, min(int(body.get("timeout") or 60), MAX_TIMEOUT))
    uid = uid_for(name) if isolated() else None
    if uid is None:
        return _run(workspace, language, code, timeout, None)
    _enter(workspace, uid)
    try:
        return _run(workspace, language, code, timeout, uid)
    finally:
        _leave(workspace)


def _run(workspace: Path, language: str, code: str, timeout: int, uid: int | None) -> dict:
    cmd, suffix = INTERPRETERS[language]
    # A private temporary folder per run (also holds the script, so it is not among the room's files).
    private_tmp = tempfile.mkdtemp(prefix="run-")
    if uid is not None:
        os.chown(private_tmp, uid, uid)
    os.chmod(private_tmp, 0o700)
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "HOME": str(workspace),
        "LANG": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "MPLBACKEND": "Agg",
        "TMPDIR": private_tmp,
    }
    script = os.path.join(private_tmp, f"main{suffix}")
    with open(script, "w", encoding="utf-8") as f:
        f.write(code)
    if uid is not None:
        os.chown(script, uid, uid)
    started = time.monotonic()
    # Output goes to files, not pipes: a background job holding a pipe open would block until the timeout.
    with tempfile.TemporaryFile() as out_f, tempfile.TemporaryFile() as err_f:
        proc = subprocess.Popen(
            [*cmd, script],
            cwd=workspace,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out_f,
            stderr=err_f,
            preexec_fn=lambda: _limits(language != "node", uid),  # noqa: PLW1509 – the only fork of this server
        )
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
        finally:
            _kill_group(proc.pid)  # nothing the code started may outlive it (background jobs, fork bombs)
            proc.wait()
            shutil.rmtree(private_tmp, ignore_errors=True)
        out_f.seek(0)
        err_f.seek(0)
        out, err = out_f.read(MAX_OUTPUT * 4), err_f.read(MAX_OUTPUT * 4)
    return {
        "exit_code": proc.returncode,
        "stdout": _clip(out),
        "stderr": _clip(err),
        "timed_out": timed_out,
        "duration": round(time.monotonic() - started, 3),
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "AgentStudioSandbox/1"

    def address_string(self) -> str:  # unix sockets have no client address
        return "local"

    def _reply(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/health":
            self._reply(
                200, {"ok": True, "languages": available_languages(), "network": NETWORK, "isolation": isolated()}
            )
        else:
            self._reply(404, {"error": "Not found"})

    def do_POST(self) -> None:
        if self.path != "/run":
            return self._reply(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_CODE * 2:
                raise ValueError("Request too large")
            body = json.loads(self.rfile.read(length) or b"{}")
            self._reply(200, run(body))
        except (ValueError, TypeError) as exc:
            self._reply(400, {"error": str(exc)})
        except Exception as exc:  # keep serving
            self._reply(500, {"error": f"{type(exc).__name__}: {exc}"})

    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write(f"sandbox: {fmt % args}\n")


class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def get_request(self):
        request, _ = super().get_request()
        return request, ("local", 0)


def main() -> None:
    SOCKET.parent.mkdir(parents=True, exist_ok=True)
    if SOCKET.exists():
        SOCKET.unlink()
    with Server(str(SOCKET), Handler) as server:
        os.chmod(SOCKET, 0o666)  # the socket directory is shared only with the app container
        sys.stderr.write(f"sandbox: listening on {SOCKET} (languages: {', '.join(available_languages())})\n")
        server.serve_forever()


if __name__ == "__main__":
    main()
