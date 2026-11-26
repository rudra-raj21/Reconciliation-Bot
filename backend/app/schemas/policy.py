from typing import Any

from pydantic import BaseModel, Field


class CompilePolicyRequest(BaseModel):
    name: str | None = None
    natural_language_rule: str = Field(min_length=5)


class CreatePolicyRequest(BaseModel):
    name: str = Field(min_length=2)
    natural_language_rule: str = Field(min_length=5)
    compiled_rule_json: dict[str, Any]
    is_active: bool = True
    created_by: str = "Finance Manager"


class PolicyResponse(BaseModel):
    id: int
    name: str
    natural_language_rule: str
    compiled_rule_json: dict[str, Any]
    is_active: bool
    created_by: str
