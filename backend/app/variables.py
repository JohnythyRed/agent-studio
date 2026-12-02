"""Room variables ({{name}} in prompts and tasks) and task templates with form fields.

Variables live in `room.config.variables` ([{name, value, description}]); a sub-room inherits the variables of
its parent rooms and may override them.
Built-ins: {{room}}, {{date}} (today, ISO), {{weekday}}, {{building}}, {{firma}} (company profile summary).
They are filled in when a run starts, so a change applies to the next run; unknown names stay as written.

Task templates live in `room.config.task_templates`: a title and description with {{field}} placeholders and
form fields the user fills in when creating a task (see `fill_template()`).
"""

import re
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from . import buildings, company
from .models import Room

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]{0,63})\s*\}\}")
BUILTINS = ("room", "date", "weekday", "building", "firma")
MAX_VARIABLES = 100
MAX_VALUE = 5000
FIELD_TYPES = ("text", "textarea", "number", "date", "select", "checkbox")
MAX_TEMPLATES = 50
MAX_FIELDS = 30
WEEKDAYS = {
    "cs": ("pondělí", "úterý", "středa", "čtvrtek", "pátek", "sobota", "neděle"),
    "en": ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
}


def check_variables(raw: Any) -> list[dict]:
    """Validated room variables (raises ValueError)."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ValueError("Variables must be a list")
    if len(raw) > MAX_VARIABLES:
        raise ValueError(f"At most {MAX_VARIABLES} variables")
    out, seen = [], set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Each variable needs a name and a value")
        name = str(item.get("name") or "").strip()
        if not NAME.match(name):
            raise ValueError(f"Invalid variable name '{name}' (letters, digits and _, not starting with a digit)")
        if name in BUILTINS:
            raise ValueError(f"'{name}' is a built-in variable")
        if name.lower() in seen:
            raise ValueError(f"Variable '{name}' is defined twice")
        seen.add(name.lower())
        value = str(item.get("value") or "")
        if len(value) > MAX_VALUE:
            raise ValueError(f"The value of '{name}' is too long (max {MAX_VALUE} characters)")
        out.append({"name": name, "value": value, "description": str(item.get("description") or "")[:300]})
    return out


def room_variables(db: Session, room: Room | None, today: date | None = None, lang: str = "cs") -> dict[str, str]:
    """All variables a room's runs see: built-ins, then parents' variables, then the room's own."""
    today = today or datetime.now(UTC).date()
    values: dict[str, str] = {
        "date": today.isoformat(),
        "weekday": WEEKDAYS.get(lang, WEEKDAYS["cs"])[today.weekday()],
        "building": buildings.current().name,
        "firma": company.summary(company.get(db)),
    }
    chain: list[Room] = []
    seen: set[str] = set()
    node = room
    while node is not None and node.id not in seen and len(chain) < 20:
        seen.add(node.id)
        chain.append(node)
        node = db.get(Room, node.parent_room_id) if node.parent_room_id else None
    for r in reversed(chain):  # the closest room wins
        for var in (r.config or {}).get("variables") or []:
            if isinstance(var, dict) and var.get("name"):
                values[str(var["name"])] = str(var.get("value") or "")
    if room is not None:
        values["room"] = room.name
    return values


def render(text: str, values: dict[str, str]) -> str:
    """Replaces {{name}} by its value; unknown names are left as they are."""
    if not text or "{{" not in text:
        return text
    return PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), text)


def placeholders(text: str) -> list[str]:
    return list(dict.fromkeys(PLACEHOLDER.findall(text or "")))


# --- task templates ---------------------------------------------------------------------------------------------


def check_templates(raw: Any) -> list[dict]:
    """Validated task templates (raises ValueError); a template without an id gets one."""
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ValueError("Task templates must be a list")
    if len(raw) > MAX_TEMPLATES:
        raise ValueError(f"At most {MAX_TEMPLATES} task templates")
    out, names, ids = [], set(), set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Invalid task template")
        name = str(item.get("name") or "").strip()[:120]
        if not name:
            raise ValueError("A task template needs a name")
        if name.casefold() in names:
            raise ValueError(f"Task template '{name}' exists twice")
        names.add(name.casefold())
        tid = str(item.get("id") or "") or uuid.uuid4().hex[:12]
        if tid in ids:
            tid = uuid.uuid4().hex[:12]
        ids.add(tid)
        title = str(item.get("title") or "").strip()[:300]
        if not title:
            raise ValueError(f"Task template '{name}' needs a task title")
        priority = str(item.get("priority") or "normal")
        if priority not in ("low", "normal", "high", "urgent"):
            raise ValueError(f"Task template '{name}': unknown priority")
        due = item.get("due_in_days")
        if due not in (None, ""):
            try:
                due = int(due)
            except (TypeError, ValueError):
                raise ValueError(f"Task template '{name}': due_in_days must be a number") from None
            if not 0 <= due <= 3650:
                raise ValueError(f"Task template '{name}': due_in_days must be 0–3650")
        else:
            due = None
        fields = _check_fields(name, item.get("fields") or [])
        out.append(
            {
                "id": tid,
                "name": name,
                "description": str(item.get("description") or "")[:500],
                "title": title,
                "body": str(item.get("body") or "")[:20000],
                "priority": priority,
                "labels": sorted({str(x).strip()[:40] for x in item.get("labels") or [] if str(x).strip()})[:20],
                "needs_review": bool(item.get("needs_review", True)),
                "due_in_days": due,
                "fields": fields,
            }
        )
    return out


def _check_fields(template: str, raw: Any) -> list[dict]:
    if not isinstance(raw, list) or len(raw) > MAX_FIELDS:
        raise ValueError(f"Task template '{template}': at most {MAX_FIELDS} fields")
    out, keys = [], set()
    for f in raw:
        if not isinstance(f, dict):
            raise ValueError(f"Task template '{template}': invalid field")
        key = str(f.get("key") or "").strip()
        if not NAME.match(key):
            raise ValueError(f"Task template '{template}': invalid field key '{key}'")
        if key in keys:
            raise ValueError(f"Task template '{template}': field '{key}' exists twice")
        keys.add(key)
        kind = str(f.get("type") or "text")
        if kind not in FIELD_TYPES:
            raise ValueError(f"Task template '{template}': unknown field type '{kind}'")
        options = [str(o).strip()[:200] for o in f.get("options") or [] if str(o).strip()][:50]
        if kind == "select" and not options:
            raise ValueError(f"Task template '{template}': the choice field '{key}' needs options")
        out.append(
            {
                "key": key,
                "label": str(f.get("label") or key)[:120],
                "type": kind,
                "required": bool(f.get("required")),
                "options": options,
                "default": str(f.get("default") or "")[:2000],
                "help": str(f.get("help") or "")[:300],
            }
        )
    return out


def find_template(room: Room, template_id: str) -> dict | None:
    for t in (room.config or {}).get("task_templates") or []:
        if isinstance(t, dict) and t.get("id") == template_id:
            return t
    return None


def _field_value(field: dict, raw: Any) -> str:
    kind = field["type"]
    if kind == "checkbox":
        return "ano" if raw in (True, "true", "1", 1, "ano", "yes") else "ne"
    value = "" if raw is None else str(raw).strip()
    if not value:
        value = field.get("default") or ""
    if not value:
        if field.get("required"):
            raise ValueError(f"Fill in '{field['label']}'")
        return ""
    if kind == "number":
        try:
            float(value.replace(",", "."))
        except ValueError:
            raise ValueError(f"'{field['label']}' must be a number") from None
    elif kind == "date":
        try:
            date.fromisoformat(value)
        except ValueError:
            raise ValueError(f"'{field['label']}' must be a date (YYYY-MM-DD)") from None
    elif kind == "select" and value not in field.get("options", []):
        raise ValueError(f"'{field['label']}': choose one of the options")
    return value[:20000]


def fill_template(template: dict, values: dict[str, Any], today: date | None = None) -> dict:
    """Task fields from a template and the form values (raises ValueError for a missing or invalid value).

    Only the form fields are filled in here; room variables stay as {{name}} and are filled in by the run.
    """
    filled = {f["key"]: _field_value(f, (values or {}).get(f["key"])) for f in template.get("fields") or []}
    title = render(template["title"], filled).strip()[:300]
    body = render(template.get("body") or "", filled)
    # Fields the text does not mention are listed under it, so nothing filled in is lost.
    used = set(placeholders(template["title"] + "\n" + (template.get("body") or "")))
    extra = [
        f"- {f['label']}: {filled[f['key']]}"
        for f in template.get("fields") or []
        if filled[f["key"]] and f["key"] not in used
    ]
    if extra:
        body = (body.rstrip() + "\n\n" + "\n".join(extra)).strip()
    due = template.get("due_in_days")
    today = today or datetime.now(UTC).date()
    return {
        "title": title or template["name"],
        "description": body,
        "priority": template.get("priority") or "normal",
        "labels": list(template.get("labels") or []),
        "needs_review": bool(template.get("needs_review", True)),
        "due_date": (today + timedelta(days=due)).isoformat() if due is not None else None,
        "template": {"id": template["id"], "name": template["name"], "values": filled},
    }
