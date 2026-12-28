"""In-memory and local-runtime state store for the Antigravity IDE bridge."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.core.config import settings

_MAX_FIELD_CHARS = 24000
_MAX_TURNS = 24
_MAX_CONTEXTS = 64


def _clip_text(value: str | None, limit: int = _MAX_FIELD_CHARS) -> str | None:
    if value is None:
        return None
    if len(value) <= limit:
        return value
    return value[:limit] + "\n... [truncated]"


def _atomic_write_text(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        if mode is not None:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
        else:
            tmp.write_text(text, encoding="utf-8")
        for attempt in range(4):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.02 * (attempt + 1))
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()


class IdeBridgeService:
    """Tracks the active card/highlight context per user and mirrors local sessions to disk."""

    def __init__(self) -> None:
        self._contexts: dict[uuid.UUID, dict[str, Any]] = {}
        self._local_user_id: uuid.UUID | None = None
        self._cached_token_path: str | None = None
        self._cached_token_mtime: float | None = None
        self._cached_token: str | None = None
        self._lock = asyncio.Lock()

    def ensure_bridge_token(self) -> str:
        """Reads or initializes the local-only bridge token file."""
        token_path = Path(settings.ide_bridge_token_file)
        try:
            existing = token_path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            existing = ""
        if existing:
            return existing
        token = secrets.token_urlsafe(36)
        _atomic_write_text(token_path, token, mode=0o600)
        return token

    def verify_bridge_token(self, offered: str | None) -> bool:
        if not offered or not settings.ide_bridge_enabled:
            return False
        token_path = Path(settings.ide_bridge_token_file)
        try:
            st = token_path.stat()
            path_key = str(token_path)
            if (
                self._cached_token_path != path_key
                or self._cached_token_mtime != st.st_mtime
                or self._cached_token is None
            ):
                self._cached_token = token_path.read_text(encoding="utf-8").strip()
                self._cached_token_path = path_key
                self._cached_token_mtime = st.st_mtime
            expected = self._cached_token
        except FileNotFoundError:
            return False
        return bool(expected) and secrets.compare_digest(offered.strip(), expected)

    def _sanitize_snapshot(self, user_id: uuid.UUID, user_email: str, raw: dict[str, Any]) -> dict[str, Any]:
        return {
            "updated_at": datetime.now(UTC).isoformat(),
            "user_id": str(user_id),
            "user_email": user_email,
            "kind": raw.get("kind") or "none",
            "card_id": raw.get("card_id"),
            "extract_id": raw.get("extract_id"),
            "deck_id": raw.get("deck_id"),
            "deck_name": raw.get("deck_name"),
            "url": _clip_text(raw.get("url"), 1024),
            "revealed": bool(raw.get("revealed", False)),
            "front": _clip_text(raw.get("front")),
            "back": _clip_text(raw.get("back")),
            "is_code_card": bool(raw.get("is_code_card", False)),
            "language": raw.get("language"),
            "starter_code": _clip_text(raw.get("starter_code"), 12000),
            "starter_tests": _clip_text(raw.get("starter_tests"), 12000),
            "reference_tests": _clip_text(raw.get("reference_tests"), 12000),
            "typed_answer": _clip_text(raw.get("typed_answer") or "", _MAX_FIELD_CHARS) or "",
            "test_code": _clip_text(raw.get("test_code") or "", _MAX_FIELD_CHARS) or "",
            "active_editor_tab": raw.get("active_editor_tab"),
            "cursor_line": raw.get("cursor_line"),
            "highlighted_text": _clip_text(raw.get("highlighted_text"), 8000),
            "highlight_context": _clip_text(raw.get("highlight_context"), 8000),
            "highlight_source": raw.get("highlight_source"),
            "code_run_result": raw.get("code_run_result"),
            "grading_result": raw.get("grading_result"),
            "guide_history": list(raw.get("guide_history") or [])[-_MAX_TURNS:],
            "discuss_history": list(raw.get("discuss_history") or [])[-_MAX_TURNS:],
            "qa_history": list(raw.get("qa_history") or [])[-_MAX_TURNS:],
            "lesson_summary": _clip_text(raw.get("lesson_summary"), 12000),
            "active_weaknesses": list(raw.get("active_weaknesses") or [])[:20],
            "pending_request": _clip_text(raw.get("pending_request"), 4000),
        }

    def _write_local_file(self, snapshot: dict[str, Any]) -> None:
        self.ensure_bridge_token()
        ctx_path = Path(settings.ide_bridge_context_file)
        _atomic_write_text(ctx_path, json.dumps(snapshot, indent=2, ensure_ascii=False), mode=0o600)

    def _read_local_file(self) -> dict[str, Any] | None:
        ctx_path = Path(settings.ide_bridge_context_file)
        try:
            raw = json.loads(ctx_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            return None
        return raw if isinstance(raw, dict) else None

    def _set_context_locked(self, user_id: uuid.UUID, snapshot: dict[str, Any]) -> None:
        self._contexts.pop(user_id, None)
        self._contexts[user_id] = snapshot
        while len(self._contexts) > _MAX_CONTEXTS:
            oldest = next(iter(self._contexts))
            self._contexts.pop(oldest, None)

    async def update_context(
        self,
        user_id: uuid.UUID,
        user_email: str,
        raw: dict[str, Any],
        *,
        persist_local_file: bool,
    ) -> dict[str, Any]:
        snapshot = self._sanitize_snapshot(user_id, user_email, raw)
        async with self._lock:
            self._set_context_locked(user_id, snapshot)
            if persist_local_file:
                self._local_user_id = user_id
                if settings.ide_bridge_enabled:
                    await asyncio.to_thread(self._write_local_file, snapshot)
        return snapshot

    async def patch_context(
        self,
        user_id: uuid.UUID,
        updates: dict[str, Any],
        *,
        persist_local_file: bool,
    ) -> dict[str, Any] | None:
        async with self._lock:
            current = self._contexts.get(user_id)
            if current is None and persist_local_file and settings.ide_bridge_enabled:
                disk = await asyncio.to_thread(self._read_local_file)
                if disk and disk.get("user_id") == str(user_id):
                    current = disk
            if current is None:
                return None
            raw_merged = {**current, **updates}
            merged = self._sanitize_snapshot(
                user_id, str(current.get("user_email") or ""), raw_merged
            )
            self._set_context_locked(user_id, merged)
            if persist_local_file:
                self._local_user_id = user_id
                if settings.ide_bridge_enabled:
                    await asyncio.to_thread(self._write_local_file, merged)
            return merged

    async def get_context(self, user_id: uuid.UUID) -> dict[str, Any] | None:
        async with self._lock:
            ctx = self._contexts.get(user_id)
            if ctx is not None:
                return ctx
        if settings.ide_bridge_enabled:
            disk = await asyncio.to_thread(self._read_local_file)
            if disk and disk.get("user_id") == str(user_id):
                return disk
        return None

    async def get_local_user_id(self) -> uuid.UUID | None:
        async with self._lock:
            if self._local_user_id is not None:
                return self._local_user_id
        if settings.ide_bridge_enabled:
            disk = await asyncio.to_thread(self._read_local_file)
            uid = disk.get("user_id") if disk else None
            if isinstance(uid, str):
                try:
                    return uuid.UUID(uid)
                except ValueError:
                    return None
        return None


ide_bridge_service = IdeBridgeService()
