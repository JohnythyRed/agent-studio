"""Company profile of the building (company.py): the schema for the form, read and save."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from .. import company
from ..access import Principal
from ..db import get_db
from .auth import current, require_auth

router = APIRouter(prefix="/api/company-profile", tags=["company"], dependencies=[Depends(require_auth)])


@router.get("")
def read(db: Session = Depends(get_db)):
    # Every user of the building may read it: the rooms they use rely on it.
    profile = company.get(db)
    return {"schema": company.SCHEMA, "profile": profile, "summary": company.summary(profile)}


@router.put("")
def save(body: dict[str, Any], p: Principal = Depends(current), db: Session = Depends(get_db)):
    p.require("settings", "edit")
    try:
        profile = company.save(db, body.get("profile", body))
    except company.ProfileError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"schema": company.SCHEMA, "profile": profile, "summary": company.summary(profile)}
