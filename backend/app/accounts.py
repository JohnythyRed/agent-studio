"""Accounts (one login, alpha database) and memberships (the user row with the same id in a building).

The building's user row holds the role, limits and whether the membership is active; the password,
the display name and the language belong to the account and are mirrored into the user rows.
"""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import func, select

from . import buildings
from .alpha_db import Account, AlphaSession
from .db import SessionLocal
from .security import hash_password

NO_PASSWORD = "!"  # user rows of buildings never hold a usable password


def normalize(username: str) -> str:
    return username.strip().lower()


def get_account(account_id: str) -> Account | None:
    with AlphaSession() as db:
        return db.get(Account, account_id)


def account_by_username(username: str) -> Account | None:
    with AlphaSession() as db:
        return db.scalar(select(Account).where(Account.username == normalize(username)))


def any_accounts() -> bool:
    with AlphaSession() as db:
        return bool(db.scalar(select(func.count(Account.id))))


def create_account(
    username: str,
    password: str,
    *,
    display_name: str = "",
    language: str = "cs",
    is_alpha: bool = False,
    must_change: bool = False,
) -> Account:
    name = normalize(username)
    with AlphaSession() as db:
        if db.scalar(select(Account).where(Account.username == name)):
            raise HTTPException(409, "This username is taken")
        account = Account(
            username=name,
            display_name=display_name or username,
            password_hash=hash_password(password),
            language=language,
            is_alpha=is_alpha,
            must_change_password=must_change,
        )
        db.add(account)
        db.commit()
        return account


def add_member(account: Account, role_id: str, *, via_alpha: bool = False, **fields):
    """The account's user row in the current building (creates or reactivates it)."""
    from .models import User

    with SessionLocal() as db:
        user = db.get(User, account.id)
        if user is None:
            user = User(
                id=account.id,
                username=account.username,
                display_name=account.display_name,
                password_hash=NO_PASSWORD,
                role_id=role_id,
                language=account.language,
                via_alpha=via_alpha,
                **fields,
            )
            db.add(user)
        else:
            user.active = True
            user.role_id = role_id
        db.commit()
        db.refresh(user)
        return user


def memberships(account_id: str, include_archived: bool = False) -> list[dict]:
    """Buildings where the account is an active member (with its role there)."""
    from .models import User

    out = []
    for b in buildings.all_buildings(include_archived=include_archived):
        with buildings.use(b), SessionLocal() as db:
            user = db.get(User, account_id)
            if user is not None and user.active:
                out.append(
                    {
                        "building": b,
                        "role": user.role.name if user.role else "",
                        "is_admin": bool(user.role and user.role.is_admin),
                        "via_alpha": bool(user.via_alpha),
                    }
                )
    return out


def mirror(account: Account) -> None:
    """Copies username / display name / language into the account's user rows in all buildings."""
    from .models import User

    for b in buildings.all_buildings():
        with buildings.use(b), SessionLocal() as db:
            user = db.get(User, account.id)
            if user is not None:
                user.username, user.display_name, user.language = (
                    account.username,
                    account.display_name,
                    account.language,
                )
                db.commit()


def touch_login(account_id: str) -> None:
    with AlphaSession() as db:
        account = db.get(Account, account_id)
        if account is not None:
            account.last_login_at = datetime.now(UTC)
            db.commit()
