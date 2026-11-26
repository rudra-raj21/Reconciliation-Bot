from decimal import Decimal
from typing import Any

from app.db.models import Policy


_SURCHARGE_CATEGORY_SYNONYMS = {
    "FREIGHT": ("freight", "shipping", "delivery", "carrier", "express", "handling"),
    "CUSTOMS": ("customs", "duty", "tariff", "import"),
    "FUEL": ("fuel", "diesel"),
    "RUSH": ("rush", "expedite", "expedited", "priority"),
}


def normalize_surcharge_category(raw: str | None, description: str = "") -> str:
    """Normalize surcharge labels/categories like 'Express Freight Charge' -> 'FREIGHT'."""
    combined = f"{raw or ''} {description}".strip().lower()
    for canonical, keywords in _SURCHARGE_CATEGORY_SYNONYMS.items():
        if any(k in combined for k in keywords):
            return canonical
    token = (raw or "OTHER").strip().upper()
    return token if token in _SURCHARGE_CATEGORY_SYNONYMS else "OTHER"


def _normalize_cond_value(field_path: str, val: Any) -> Any:
    if field_path == "surcharge.category":
        if isinstance(val, list):
            return [normalize_surcharge_category(str(v)) for v in val]
        return normalize_surcharge_category(str(val))
    if isinstance(val, list):
        return [str(v).strip().upper() for v in val]
    return val


def _eval_condition(cond: dict[str, Any], ctx: dict[str, Any]) -> bool:
    field_path = cond.get("field", "")
    op = cond.get("op", "==")
    target = _normalize_cond_value(field_path, cond.get("value"))

    cur: Any = ctx
    for part in field_path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False

    if field_path == "surcharge.category":
        cur = normalize_surcharge_category(str(cur), str(ctx.get("surcharge", {}).get("description", "")))

    if op in ("==", "!=", "<", "<=", ">", ">="):
        try:
            lhs = cur if isinstance(cur, Decimal) else Decimal(str(cur).replace(",", ""))
            rhs = target if isinstance(target, Decimal) else Decimal(str(target).replace(",", ""))
        except Exception:
            lhs = str(cur).strip().upper()
            rhs = str(target).strip().upper()

        if op == "==":
            return lhs == rhs
        if op == "!=":
            return lhs != rhs
        if op == "<":
            return lhs < rhs
        if op == "<=":
            return lhs <= rhs
        if op == ">":
            return lhs > rhs
        if op == ">=":
            return lhs >= rhs

    if op == "in":
        allowed = [str(v).strip().upper() for v in (target or [])]
        return str(cur).strip().upper() in allowed

    if op == "not_in":
        blocked = [str(v).strip().upper() for v in (target or [])]
        return str(cur).strip().upper() not in blocked

    return False


def evaluate_policies_for_scope(
    policies: list[Policy],
    scope: str,
    context: dict[str, Any],
) -> tuple[str | None, list[Policy]]:
    """Evaluate active policies matching `scope` ordered by descending (priority, id).

    200 restrictive rules > 150 custom permissive rules > 100 baseline surcharge holds.
    Returns (winning_action, [winning_policy]).
    """
    allowed_scopes = {scope.upper()}
    if scope.upper() == "SURCHARGE":
        allowed_scopes.add("TOTAL_VARIANCE")

    scoped = [
        p
        for p in policies
        if p.is_active and str((p.compiled_rule_json or {}).get("scope", "")).upper() in allowed_scopes
    ]
    scoped.sort(key=lambda p: (int((p.compiled_rule_json or {}).get("priority", 0)), p.id), reverse=True)

    for pol in scoped:
        conditions = (pol.compiled_rule_json or {}).get("conditions", [])
        if conditions and all(_eval_condition(c, context) for c in conditions):
            return str(pol.compiled_rule_json.get("action", "QUARANTINE")), [pol]

    return None, []
