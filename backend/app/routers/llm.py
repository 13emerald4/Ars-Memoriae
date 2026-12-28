"""LLM engine status — local Ollama models and Antigravity subscription CLI (`agy`)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.netutil import is_local_request
from app.db import get_db
from app.models import User
from app.routers.deps import current_user, full_session_user
from app.services.antigravity_usage_service import (
    clear_antigravity_usage_logs,
    enrich_subscription_with_in_app_usage,
    fetch_antigravity_subscription_quota,
    flush_pending_quota_probes,
    summarize_antigravity_token_usage,
)
from app.services.grading_service import (
    GradingService,
    GradingUnavailable,
    is_allowed_qwen_coder_model,
    is_antigravity_authorized,
    is_antigravity_model,
    model_provider,
    ollama_trust_env,
)

router = APIRouter(prefix="/api", tags=["llm"])


@router.get("/models")
async def list_models(user: User = Depends(current_user)) -> dict:
    service = GradingService.for_user(user)
    try:
        engines = await service.verify_all_engines()
    except GradingUnavailable as exc:
        return {
            "models": [],
            "active": service.model,
            "provider": model_provider(service.model),
            "error": str(exc),
        }

    combined = list(
        dict.fromkeys([
            *engines["ollama"]["models"],
            *engines["antigravity"]["models"],
        ])
    )
    active_provider = model_provider(service.model)
    active_err = engines[active_provider]["error"] if not combined else None
    return {
        "models": combined,
        "active": service.model,
        "provider": active_provider,
        "providers": engines,
        "error": active_err,
    }


@router.get("/llm/status")
async def llm_status(user: User = Depends(current_user)) -> dict:
    """Checks both Antigravity subscription CLI (owner only) and local Ollama connectivity, models, and VRAM."""
    from app.services.hardware_service import get_vram_metrics

    service = GradingService.for_user(user)
    engines = await service.verify_all_engines()
    effective_model = service.model
    provider = model_provider(effective_model)
    ollama_info = engines["ollama"]
    agy_info = engines["antigravity"]
    combined = list(dict.fromkeys([*ollama_info["models"], *agy_info["models"]]))

    if provider == "antigravity":
        connected = bool(agy_info["connected"])
        model_ready = connected and is_antigravity_model(effective_model)
        base_url = "Antigravity Subscription (agy CLI)"
        error = agy_info["error"] if not connected else None
        vram_data = None
    else:
        connected = bool(ollama_info["connected"])
        has_qwen = any(is_allowed_qwen_coder_model(m) for m in ollama_info["models"])
        model_ready = has_qwen or (
            is_allowed_qwen_coder_model(effective_model)
            and effective_model in ollama_info["models"]
        )
        base_url = service.base_url
        error = ollama_info["error"] if not connected else None
        # nvidia-smi plus a synchronous HTTP probe: seconds of blocking if run
        # on the event loop, during which no other request is served.
        vram_data = await asyncio.to_thread(get_vram_metrics, effective_model, service.base_url)

    return {
        "connected": connected,
        "provider": provider,
        "base_url": base_url,
        "model": effective_model,
        "models_installed": combined,
        "model_ready": model_ready,
        "error": error,
        "vram": vram_data,
        "providers": engines,
    }


@router.get("/llm/vram")
async def get_vram(model: str | None = None, user: User = Depends(current_user)) -> dict:
    """Returns live VRAM telemetry: capacity, available, and active model VRAM usage."""
    from app.core.config import settings
    from app.services.hardware_service import get_vram_metrics

    if model and is_antigravity_model(model) and not is_antigravity_authorized(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Antigravity subscription models are only available for authorized owner accounts.",
        )
    target_model = model or GradingService.for_user(user).model
    return await asyncio.to_thread(get_vram_metrics, target_model, settings.ollama_base_url)


@router.get("/llm/hardware")
async def hardware_specs(_user: User = Depends(current_user)) -> dict:
    """Returns detected host hardware specifications and recommended model options."""
    from app.services.hardware_service import detect_hardware

    return (await asyncio.to_thread(detect_hardware)).to_dict()


class PullModelRequest(BaseModel):
    model: str


@router.post("/llm/pull")
async def pull_model(
    body: PullModelRequest,
    request: Request,
    user: User = Depends(full_session_user),
) -> dict:
    """Pull an approved local Ollama model via Ollama's /api/pull endpoint."""
    if not settings.allow_remote_code_execution and not is_local_request(request):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Pulling host Ollama models is restricted to local sessions.",
        )

    model_name = body.model.strip()
    if not is_allowed_qwen_coder_model(model_name):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"Model '{model_name}' is not an allowed local Ollama model.",
        )

    try:
        async with httpx.AsyncClient(
            timeout=600.0,
            trust_env=ollama_trust_env(settings.ollama_base_url),
        ) as client:
            resp = await client.post(
                f"{settings.ollama_base_url}/api/pull",
                json={"name": model_name, "stream": False},
            )
    except httpx.ConnectError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            f"Could not connect to Ollama at {settings.ollama_base_url}. Make sure Ollama is running.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Failed to pull '{model_name}' from Ollama: {exc}",
        ) from exc

    err_detail = ""
    data: dict = {}
    try:
        data = resp.json()
        err_detail = data.get("error") or ""
    except Exception:
        err_detail = resp.text

    if resp.status_code >= 400 or err_detail:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Ollama pull failed for '{model_name}': {err_detail or f'HTTP {resp.status_code}'}",
        )

    service = GradingService.for_user(user)
    engines = await service.verify_all_engines()
    combined = list(dict.fromkeys([*engines["ollama"]["models"], *engines["antigravity"]["models"]]))
    return {
        "ok": True,
        "model": model_name,
        "status": data.get("status", "success"),
        "models_installed": combined,
    }


@router.get("/llm/antigravity/usage")
async def antigravity_usage(
    refresh: bool = False,
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return live Antigravity subscription quota (`agy usage`) and Ars Memoriae `agy` token ledger."""
    if not is_antigravity_authorized(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Antigravity subscription telemetry is only available for authorized owner accounts.",
        )

    await flush_pending_quota_probes()
    active_model = GradingService.for_user(user).model
    subscription, tokens = await asyncio.gather(
        fetch_antigravity_subscription_quota(active_model=active_model, force_refresh=refresh),
        summarize_antigravity_token_usage(db, user.id),
    )
    subscription = await enrich_subscription_with_in_app_usage(db, user.id, subscription)
    return {
        "checked_at": datetime.now(UTC).isoformat(),
        "active_model": active_model,
        "subscription": subscription,
        "tokens": tokens,
    }


@router.delete("/llm/antigravity/usage/logs")
async def reset_antigravity_usage_logs(
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Clear local Ars Memoriae `agy` token usage logs for the authorized owner."""
    if not is_antigravity_authorized(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "Antigravity subscription telemetry is only available for authorized owner accounts.",
        )
    deleted = await clear_antigravity_usage_logs(db, user.id)
    return {"ok": True, "deleted": deleted}


