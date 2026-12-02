"""Start-up of the alpha level: alpha database, the main building, migrations of every building.

An installation from before buildings becomes the main building as it is (its files stay where they are,
only the room workspaces move to data/workspaces/<building id>/), and its users become accounts with the
same ids – their passwords and sessions keep working. Its administrators become alpha administrators.
"""

import logging
import re
import shutil

from sqlalchemy import func, select

from . import buildings
from .alpha_db import Account, AlphaSession, BuildingRow, run_alpha_migrations
from .config import get_settings
from .db import SessionLocal, run_migrations

log = logging.getLogger(__name__)

ROOM_DIR = re.compile(r"^[0-9a-f]{32}$")


def bootstrap() -> None:
    run_alpha_migrations()
    with AlphaSession() as db:
        if db.scalar(select(func.count(BuildingRow.id))) == 0:
            db.add(BuildingRow(slug=buildings.MAIN_SLUG, name="Hlavní budova", path="", trusted=True))
            db.commit()
    buildings.refresh()
    main = buildings.main()
    _move_main_workspaces(main)
    for b in buildings.all_buildings():
        with buildings.use(b):
            run_migrations()
    with buildings.use(main):
        _import_accounts()
        _preset_password()


def _move_main_workspaces(main: buildings.Building) -> None:
    """Old layout data/workspaces/<room id>/ → data/workspaces/<main building id>/<room id>/."""
    root = get_settings().workspaces_root
    known = {b.id for b in buildings.all_buildings()}
    target = root / main.id
    for entry in list(root.iterdir()) if root.is_dir() else []:
        if entry.is_dir() and ROOM_DIR.match(entry.name) and entry.name not in known:
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(str(entry), str(target / entry.name))
            log.info("Moved workspace %s into the main building", entry.name)


def _import_accounts() -> None:
    """Users of the original installation become accounts (once, when there are no accounts yet)."""
    from .models import User

    with AlphaSession() as adb:
        if adb.scalar(select(func.count(Account.id))):
            return
        with SessionLocal() as db:
            users = db.scalars(select(User)).all()
            for u in users:
                adb.add(
                    Account(
                        id=u.id,
                        username=u.username,
                        display_name=u.display_name,
                        password_hash=u.password_hash,
                        language=u.language,
                        must_change_password=u.must_change_password,
                        session_version=u.session_version,
                        active=True,
                        is_alpha=bool(u.role and u.role.is_admin),
                        created_at=u.created_at,
                        last_login_at=u.last_login_at,
                    )
                )
        adb.commit()
        if users:
            log.info("Imported %d users of the main building as accounts", len(users))


def _preset_password() -> None:
    """AGENT_STUDIO_PASSWORD creates the alpha administrator "admin" on a fresh install."""
    from .accounts import add_member, create_account

    password = get_settings().password
    if not password:
        return
    with AlphaSession() as adb:
        if adb.scalar(select(func.count(Account.id))):
            return
    account = create_account("admin", password, display_name="Admin", is_alpha=True)
    add_member(account, role_id="admin")
