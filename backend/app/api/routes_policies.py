from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Policy
from app.db.session import get_db
from app.schemas.policy import CompilePolicyRequest, CreatePolicyRequest
from app.services.policy_engine import compile_natural_language_policy, re_evaluate_cases


class ReEvaluateRequest(BaseModel):
    include_approved: bool = True


class PatchPolicyRequest(BaseModel):
    is_active: bool | None = None


router = APIRouter(prefix="/api/v1/policies", tags=["policies"])


def _serialize_policy(p: Policy) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "natural_language_rule": p.natural_language_rule,
        "compiled_rule_json": p.compiled_rule_json,
        "is_active": p.is_active,
        "created_by": p.created_by,
        "created_at": p.created_at.isoformat(),
    }


@router.get("")
def list_policies(db: Session = Depends(get_db)) -> dict[str, Any]:
    rows = db.scalars(select(Policy).order_by(Policy.id.desc())).all()
    return {"policies": [_serialize_policy(p) for p in rows]}


@router.post("/compile")
def compile_policy(req: CompilePolicyRequest) -> dict[str, Any]:
    ast = compile_natural_language_policy(req.natural_language_rule)
    return {
        "name": req.name or f"Custom {ast['scope'].title()} Rule",
        "natural_language_rule": req.natural_language_rule,
        "compiled_rule_json": ast,
    }


@router.post("")
def create_policy(req: CreatePolicyRequest, db: Session = Depends(get_db)) -> dict[str, Any]:
    rule_ast = dict(req.compiled_rule_json)
    action = str(rule_ast.get("action", "")).upper()
    if action in ("QUARANTINE", "REQUIRE_CFO_APPROVAL") and int(rule_ast.get("priority", 0)) < 200:
        rule_ast["priority"] = 200
    elif action == "AUTO_APPROVE" and int(rule_ast.get("priority", 0)) < 150:
        rule_ast["priority"] = 150

    pol = Policy(
        name=req.name,
        natural_language_rule=req.natural_language_rule,
        compiled_rule_json=rule_ast,
        is_active=req.is_active,
        created_by=req.created_by,
    )
    db.add(pol)
    db.commit()
    db.refresh(pol)
    return _serialize_policy(pol)


@router.patch("/{policy_id}/toggle")
def toggle_policy(policy_id: int, db: Session = Depends(get_db)) -> dict[str, Any]:
    pol = db.get(Policy, policy_id)
    if not pol:
        raise HTTPException(status_code=404, detail="Policy not found")
    pol.is_active = not pol.is_active
    db.commit()
    db.refresh(pol)
    return _serialize_policy(pol)


@router.patch("/{policy_id}")
def patch_policy(
    policy_id: int,
    req: PatchPolicyRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    pol = db.get(Policy, policy_id)
    if not pol:
        raise HTTPException(status_code=404, detail="Policy not found")
    pol.is_active = req.is_active if (req and req.is_active is not None) else (not pol.is_active)
    db.commit()
    db.refresh(pol)
    return _serialize_policy(pol)


@router.post("/re-evaluate")
def re_evaluate(
    req: ReEvaluateRequest | None = Body(default=None),
    include_approved: bool | None = Query(default=None),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    inc = include_approved if include_approved is not None else (req.include_approved if req else True)
    return re_evaluate_cases(db, include_approved=inc)
