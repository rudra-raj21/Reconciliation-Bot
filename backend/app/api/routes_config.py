from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

from app.config import settings


router = APIRouter(prefix="/api/v1/config", tags=["config"])


class AiModeUpdateRequest(BaseModel):
    demo_mock_ai: bool


def _mode_payload() -> dict[str, Any]:
    return {
        "demo_mock_ai": settings.demo_mock_ai,
        "has_gemini_api_key": bool(settings.gemini_api_key),
        "gemini_model": settings.gemini_model,
        "mode_label": "Live Gemini 3.8 Flash",
    }


@router.get("/ai-mode")
def get_ai_mode() -> dict[str, Any]:
    return _mode_payload()


@router.post("/ai-mode")
def set_ai_mode(req: AiModeUpdateRequest) -> dict[str, Any]:
    settings.demo_mock_ai = req.demo_mock_ai
    return _mode_payload()
