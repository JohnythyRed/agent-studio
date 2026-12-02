"""An installation from before buildings becomes the main building; its users become accounts."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

SCRIPT = textwrap.dedent(
    """
    import sqlite3, uuid
    from pathlib import Path
    from alembic import command
    from alembic.config import Config
    from app.config import get_settings
    from app.security import hash_password

    root = get_settings().data_root
    # 1) The old installation: a database at the data root (migrated to the last revision before buildings).
    cfg = Config(str(Path("alembic.ini")))
    cfg.set_main_option("script_location", "migrations")
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{root / 'agent_studio.db'}")
    command.upgrade(cfg, "0023")
    con = sqlite3.connect(root / "agent_studio.db")
    uid = uuid.uuid4().hex
    con.execute(
        "INSERT INTO users (id, username, display_name, password_hash, role_id, active, must_change_password,"
        " language, limits, session_version, created_at) VALUES (?, 'jan', 'Jan', ?, 'admin', 1, 0, 'cs', '{}', 3,"
        " '2026-01-01 00:00:00')",
        (uid, hash_password("stare-heslo")),
    )
    con.commit()
    con.close()
    room = uuid.uuid4().hex
    (root / "workspaces" / room).mkdir(parents=True)
    (root / "workspaces" / room / "notes.md").write_text("hello")

    # 2) The new version starts.
    from app.bootstrap import bootstrap
    from app import buildings
    from app.accounts import get_account
    from app.security import verify_password

    bootstrap()
    main = buildings.main()
    account = get_account(uid)
    assert account and account.username == "jan" and account.is_alpha and account.session_version == 3
    assert verify_password("stare-heslo", account.password_hash)
    assert (root / "workspaces" / main.id / room / "notes.md").read_text() == "hello"
    assert not (root / "workspaces" / room).exists()
    assert main.slug == "hlavni" and main.trusted and main.path == ""
    bootstrap()  # a second start changes nothing
    print("OK")
    """
)


def test_old_installation_becomes_main_building(tmp_path):
    env = {**os.environ, "AGENT_STUDIO_DATA_DIR": str(tmp_path / "data")}
    cmd = [sys.executable, "-c", SCRIPT]
    r = subprocess.run(cmd, cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout[-2000:] + r.stderr[-4000:]
