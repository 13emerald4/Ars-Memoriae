"""LLM grading subsystem (§4) — local Ollama models and Antigravity subscription CLI (`agy`).

Ollama calls go to the local daemon at OLLAMA_BASE_URL; Antigravity calls invoke
the local `agy` CLI using your signed-in Antigravity subscription (no API key).

1. JSON output is requested (Ollama's ``format: "json"`` or ``agy --json-schema``)
   but still parsed tolerantly, since models wrap JSON in prose or code fences.
2. Every outbound call is wrapped so an unreachable daemon/CLI, an unavailable
   model, or a malformed response raises ``GradingUnavailable``, which the router
   turns into ``degraded_to_manual`` (§4.3) rather than a 500.
3. The model scores correctness 0-100 rather than picking a grade directly —
   that's the actual feedback the user sees and the LLM reasons about. The
   4-point grade FSRS schedules on is derived from the score
   (``grade_for_score``); it can't be scored away, since py-fsrs's
   stability/difficulty transitions are only defined per discrete rating.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import ipaddress
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from app.core.config import settings
from app.services.document_service import quote_is_grounded
from app.services.grading_profiles import (
    ALWAYS_ESCALATE,
    CARD_GEN_PROMPT,
    DOC_CARD_GEN_PROMPT,
    LEECH_PROMPT,
    LESSON_DIFFICULTY_GUIDES,
    LESSON_PROMPT,
    POST_GRADE_DISCUSS_PROMPT,
    SOCRATIC_LINE_HINT_PROMPT,
    SOCRATIC_PROMPT,
    WEAKNESS_HINT_PROMPT,
    build_prompt,
)
from app.services.llm_client import (
    GradingUnavailable,
    _close_unterminated_json,  # noqa: F401
    borrow_http_client,
    parse_json,
    parse_score,
)
from app.services.question_format_service import (
    format_question_with_code_blocks,
    split_solution_and_reference_tests,
    strip_exhaustive_assignment_comments,
)

log = logging.getLogger(__name__)

SCORE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "score": {"type": "NUMBER"},
        "confidence": {"type": "NUMBER"},
        "matched_points": {"type": "ARRAY", "items": {"type": "STRING"}},
        "missed_points": {"type": "ARRAY", "items": {"type": "STRING"}},
        "overlooked_phrases": {"type": "ARRAY", "items": {"type": "STRING"}},
        "weaknesses": {"type": "ARRAY", "items": {"type": "STRING"}},
        "improvements": {"type": "ARRAY", "items": {"type": "STRING"}},
        "persistent_weaknesses": {"type": "ARRAY", "items": {"type": "STRING"}},
        "reasoning": {"type": "STRING"},
        "socratic_followup": {"type": "STRING"},
    },
    "required": ["score", "confidence", "reasoning"],
}

BOTH_SCORE_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "solution": SCORE_SCHEMA,
        "tests": SCORE_SCHEMA,
    },
    "required": ["solution", "tests"],
}

GRADES = ("again", "hard", "good", "easy")
# High to low so the first band a score clears wins; below all of these is
# "again". These mirror the scale described to the model in BASE_PROMPT.
SCORE_BANDS: tuple[tuple[float, str], ...] = ((90, "easy"), (70, "good"), (40, "hard"))
# Score points per grade step of accumulated calibration bias (apply_bias).
# Bands are 30-40 points wide, so 20 moves a mid-band score into the next one
# without letting a modest bias leapfrog two grades.
BIAS_SCORE_STEP = 20.0
# §Socratic AI Guide: how much of the reference answer's content words a
# guide message can echo before it counts as leaking the answer rather than
# hinting at it. The same overlap heuristic §4.3 uses to sanity-check grades.
SOCRATIC_LEAK_THRESHOLD = 0.75
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from", "in", "is", "it",
    "of", "on", "or", "that", "the", "to", "was", "were", "with",
}


class VramExhaustedError(GradingUnavailable):
    """Raised when the local Ollama model ran out of GPU VRAM or host memory."""

    def __init__(
        self,
        message: str,
        failed_model: str,
        fallback_model: str | None = None,
        available_models: list[str] | None = None,
    ):
        super().__init__(message)
        self.message = str(message)
        self.failed_model = failed_model
        self.fallback_model = fallback_model
        self.available_models = available_models or []


def is_memory_or_vram_error(exc: Exception | str) -> bool:
    """Detects whether an Ollama error is caused by VRAM or host memory exhaustion."""
    parts: list[str] = []
    if isinstance(exc, str):
        parts.append(exc)
    else:
        parts.append(str(exc))
        resp = getattr(exc, "response", None)
        if resp is not None:
            with contextlib.suppress(Exception):
                parts.append(resp.text)
        cause = getattr(exc, "__cause__", None)
        if cause is not None:
            parts.append(str(cause))
            cause_resp = getattr(cause, "response", None)
            if cause_resp is not None:
                with contextlib.suppress(Exception):
                    parts.append(cause_resp.text)
    text = " ".join(parts).lower()
    return any(
        phrase in text
        for phrase in (
            "cudamalloc failed",
            "out of memory",
            "unable to allocate",
            "memory layout cannot be allocated",
            "cuda0 buffer",
            "cpu buffer",
            "exit status 2",
            "panic: unable to load model",
            "exit status -1073741819",
            "llama runner process has terminated",
            "model runner has unexpectedly stopped",
            "resource limitations or an internal error",
            "cuda error",
        )
    )


ALLOWED_QWEN_CODER_SIZES: tuple[str, ...] = ("7b",)

ANTIGRAVITY_MODEL_PREFIX = "antigravity:"
ANTIGRAVITY_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "antigravity:gemini-helium-low",
        "slug": "gemini-helium-low",
        "name": "Gemini Helium (Low)",
        "tier": "Fast / Low Thinking",
    },
    {
        "id": "antigravity:gemini-helium-medium",
        "slug": "gemini-helium-medium",
        "name": "Gemini Helium (Medium)",
        "tier": "Balanced Thinking",
    },
    {
        "id": "antigravity:gemini-helium-high",
        "slug": "gemini-helium-high",
        "name": "Gemini Helium (High)",
        "tier": "Deep Thinking",
    },
)
ANTIGRAVITY_KNOWN_SLUGS: frozenset[str] = frozenset(m["slug"] for m in ANTIGRAVITY_CATALOG)
_AGY_MODELS_CACHE: tuple[float, list[str], str | None, str | None] | None = None


def is_allowed_qwen_coder_model(model_name: str | None) -> bool:
    """Returns True for the 3 approved local Ollama models:
    - Qwen 3.5 9B (The Heavy Generalist)
    - Qwen2.5-Coder 7B (The Technical Specialist)
    - Qwen 3.5 4B (The Speed Demon)
    Supports quantization/instruct tag variants of those exact model sizes.
    """
    if not model_name:
        return False
    m = model_name.lower().strip()
    # Never allow embeddings or rerankers
    if "embed" in m or "rerank" in m:
        return False
    # Qwen 3.5 (9B The Heavy Generalist, 4B The Speed Demon)
    if "qwen3.5" in m or "qwen-3.5" in m:
        return bool(re.search(r"(^|[:\-_])(9b|4b)([:\-_]|$)", m))
    # Qwen 2.5 Coder 7B (The Technical Specialist)
    if "qwen2.5-coder" in m:
        for size in ALLOWED_QWEN_CODER_SIZES:
            pattern = rf"(^|[:\-_]){re.escape(size)}([:\-_]|$)"
            if re.search(pattern, m):
                return True
    return False


def is_antigravity_model(model_name: str | None) -> bool:
    """Returns True when model_name selects an approved Antigravity Gemini Helium model."""
    if not model_name:
        return False
    m = model_name.lower().strip()
    if not m.startswith(ANTIGRAVITY_MODEL_PREFIX):
        return False
    slug = m[len(ANTIGRAVITY_MODEL_PREFIX) :]
    return slug in ANTIGRAVITY_KNOWN_SLUGS


def strip_antigravity_prefix(model_name: str) -> str:
    """Converts `antigravity:<slug>` to the bare CLI `--model <slug>` string."""
    m = model_name.strip()
    if m.lower().startswith(ANTIGRAVITY_MODEL_PREFIX):
        return m[len(ANTIGRAVITY_MODEL_PREFIX) :].lower()
    return m


def split_antigravity_model_and_effort(cli_slug: str) -> tuple[str, str | None]:
    """Splits compound CLI slug (e.g. gemini-3.8-flash-low) into (model, effort).

    `agy` CLI accepts `--model <base>` and `--effort <low|medium|high|xhigh|max>`.
    Passing a compound slug with empty effort (`--model gemini-3.8-flash-low --effort ""`)
    triggers `invalid model selection: model gemini-3.8-flash-low is not recognized as a known model`
    if agy hasn't resolved dynamic compound aliases. Decomposing into
    `--model gemini-3.8-flash --effort low` ensures reliable CLI execution.
    """
    cleaned = cli_slug.strip().lower()
    for effort in ("low", "medium", "high", "xhigh", "max"):
        suffix = f"-{effort}"
        if cleaned.endswith(suffix):
            base = cleaned[: -len(suffix)]
            if base in ("gemini-3.8-flash", "gpt-oss-120b", "gemini-3.8-pro", "gemini-2.5-flash"):
                return base, effort
    return cleaned, None



def is_allowed_grading_model(model_name: str | None) -> bool:
    """Returns True for approved local Ollama models and Antigravity subscription models."""
    return is_allowed_qwen_coder_model(model_name) or is_antigravity_model(model_name)


def validate_grading_model_name(model_name: str | None) -> str | None:
    """Shared Pydantic validator helper for user/request grading model selection."""
    if model_name is None:
        return None
    cleaned = model_name.strip()
    if not is_allowed_grading_model(cleaned):
        raise ValueError(
            f"Model '{model_name}' is not permitted. Choose one of the approved models: "
            "Gemini Helium (Low/Medium/High), Qwen 3.5 9B, Qwen2.5-Coder 7B, or Qwen 3.5 4B."
        )
    return cleaned.lower() if is_antigravity_model(cleaned) else cleaned


def model_provider(model_name: str | None) -> str:
    """Returns 'antigravity' for subscription models, otherwise 'ollama'."""
    return "antigravity" if is_antigravity_model(model_name) else "ollama"


def is_antigravity_authorized(user: Any | None) -> bool:
    """True only when user's verified email is explicitly allowlisted to use host Antigravity subscription."""
    allowed = settings.antigravity_allowed_email_set
    if not allowed or user is None:
        return False
    email = (getattr(user, "email", None) or "").strip().lower()
    return bool(email) and email in allowed


def resolve_model(model_name: str | None, *, allow_antigravity: bool = False) -> str:
    """The requested model if permitted for this caller (Ollama or authorized Antigravity), else default."""
    if model_name:
        cleaned = model_name.strip()
        if is_allowed_qwen_coder_model(cleaned):
            return cleaned
        if allow_antigravity and is_antigravity_model(cleaned):
            return cleaned.lower()
    return settings.default_grading_model


def _to_standard_json_schema(schema: Any) -> Any:
    """Recursively lowers uppercase GenAI/Ollama JSON Schema types for standard JSON Schema."""
    if isinstance(schema, list):
        return [_to_standard_json_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k == "type" and isinstance(v, str):
            out[k] = v.lower()
        else:
            out[k] = _to_standard_json_schema(v)
    return out


@lru_cache(maxsize=4)
def _resolve_antigravity_cached(configured: str) -> str | None:
    found = shutil.which(configured)
    if found:
        return found
    candidate_path = Path(configured)
    if candidate_path.is_file():
        return str(candidate_path)
    win_default = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
    if win_default.is_file():
        return str(win_default)
    return None


def resolve_antigravity_executable() -> str | None:
    """Locate the local `agy` CLI executable if installed."""
    configured = (settings.antigravity_cli_path or "agy").strip()
    return _resolve_antigravity_cached(configured)


_CLI_ALLOWED_ENV_KEYS = frozenset({
    "PATH",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "HOME",
    "USERPROFILE",
    "HOMEDRIVE",
    "HOMEPATH",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "TEMP",
    "TMP",
    "TMPDIR",
    "LANG",
    "LC_ALL",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
})
_CLI_ALLOWED_ENV_PREFIXES = ("XDG_", "AGY_", "ANTIGRAVITY_", "GOOGLE_CLOUD_")


def _cli_subprocess_env() -> dict[str, str]:
    """Scrub backend secrets (SECRET_KEY, DATABASE_URL, etc.) from agentic CLI child env."""
    return {
        k: v
        for k, v in os.environ.items()
        if k.upper() in _CLI_ALLOWED_ENV_KEYS or k.upper().startswith(_CLI_ALLOWED_ENV_PREFIXES)
    }


def _antigravity_sandbox_dir() -> Path:
    """Persistent empty working directory for headless `agy` calls.

    Reusing one empty directory avoids both repo context bloat and Windows
    WinError 32 failures when background child processes keep a handle on cwd.
    """
    sandbox = Path(tempfile.gettempdir()) / "ars_memoriae_agy"
    sandbox.mkdir(parents=True, exist_ok=True)
    return sandbox


def _parse_agy_models_output(raw_stdout: str) -> list[str]:
    models: list[str] = []
    seen: set[str] = set()
    for line in raw_stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        slug = line.split("\t", 1)[0].split(None, 1)[0].strip().lower()
        prefixed = f"{ANTIGRAVITY_MODEL_PREFIX}{slug}"
        if is_antigravity_model(prefixed) and prefixed not in seen:
            seen.add(prefixed)
            models.append(prefixed)
    return models


def _run_cli_subprocess_sync(
    cmd: list[str],
    cwd: str,
    timeout: float,
) -> tuple[int, bytes, bytes]:
    """Thread-pool subprocess runner used when the active event loop cannot spawn
    subprocesses (Windows ``SelectorEventLoop`` under ``uvicorn --reload``)."""
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=_cli_subprocess_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        stdout_b, stderr_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.communicate(timeout=3)
        raise TimeoutError from exc
    return int(proc.returncode or 0), stdout_b or b"", stderr_b or b""


async def _run_cli_subprocess(
    cmd: list[str],
    *,
    cwd: str,
    timeout: float,
) -> tuple[int, bytes, bytes]:
    """Run a non-interactive CLI command asynchronously with SelectorEventLoop fallback."""
    proc: asyncio.subprocess.Process | None = None
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=cwd,
            env=_cli_subprocess_env(),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except NotImplementedError:
        return await asyncio.to_thread(_run_cli_subprocess_sync, cmd, cwd, timeout)

    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return int(proc.returncode or 0), stdout_b, stderr_b
    except (asyncio.CancelledError, TimeoutError):
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError, OSError):
                proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
        raise


async def discover_antigravity_models(
    force_refresh: bool = False,
) -> tuple[list[str], str | None, str | None]:
    """Query `agy models` asynchronously using cached subscription credentials.

    Returns ``(models, cli_path, error_message)``. Positive results are cached
    briefly to avoid spawning subprocesses on every UI poll.
    """
    global _AGY_MODELS_CACHE
    now = time.monotonic()
    if not force_refresh and _AGY_MODELS_CACHE is not None:
        cached_at, cached_models, cached_cli, cached_err = _AGY_MODELS_CACHE
        if cached_models and (now - cached_at) < 60.0:
            return list(cached_models), cached_cli, cached_err

    cli_path = resolve_antigravity_executable()
    if not cli_path:
        return (
            [],
            None,
            "Antigravity CLI ('agy') was not found on PATH or in AppData\\Local\\agy\\bin\\agy.exe.",
        )

    try:
        returncode, stdout_b, stderr_b = await _run_cli_subprocess(
            [cli_path, "models"],
            cwd=str(_antigravity_sandbox_dir()),
            timeout=15.0,
        )
        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace").strip()
        if returncode != 0:
            msg = stderr or stdout.strip() or f"agy models exited with code {returncode}"
            return [], cli_path, msg
        models = _parse_agy_models_output(stdout)
        if not models:
            return [], cli_path, stderr or "No Antigravity models were returned by `agy models`."
        _AGY_MODELS_CACHE = (now, list(models), cli_path, None)
        return models, cli_path, None
    except TimeoutError:
        return (
            [],
            cli_path,
            "Timed out querying `agy models`. Run `agy` in a terminal once to confirm your Antigravity sign-in.",
        )
    except Exception as exc:
        return [], cli_path, f"Failed to run `agy models`: {exc}"


def is_loopback_url(url: str) -> bool:
    """Return True when *url* targets the local loopback interface."""
    host = (urlparse(url).hostname or "").strip().lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ollama_trust_env(base_url: str) -> bool:
    """Use environment proxy settings only when Ollama is on a non-loopback host."""
    return not is_loopback_url(base_url)


async def find_local_fallback_models(
    base_url: str,
    current_model: str,
) -> tuple[str | None, list[str]]:
    """Returns (next_biggest_model, all_smaller_models) from installed local Ollama models.
    Strictly restricted to allowed local models (Qwen 3.5 9B, Qwen2.5-Coder 7B, Qwen 3.5 4B).
    """
    try:
        async with borrow_http_client(
            timeout=4.0,
            trust_env=ollama_trust_env(base_url),
            httpx_module=httpx,
        ) as client:
            resp = await client.get(f"{base_url}/api/tags")
            if resp.status_code != 200:
                return None, []
            data = resp.json()
            models = data.get("models", [])
    except Exception as exc:
        log.warning("Could not query Ollama tags: %s", exc)
        return None, []

    installed: list[dict[str, Any]] = []
    for m in models:
        name = m.get("name", "")
        if not is_allowed_qwen_coder_model(name):
            continue
        size = m.get("size", 0)
        installed.append({"name": name, "size": size})

    # Sort descending by size (e.g. 7B -> 3B -> 1.5B)
    installed.sort(key=lambda x: x["size"], reverse=True)

    current_size = None
    for m in installed:
        if m["name"] == current_model:
            current_size = m["size"]
            break

    smaller: list[str] = []
    for m in installed:
        if m["name"] == current_model:
            continue
        if (current_size is not None and m["size"] < current_size) or (current_size is None and m["name"] != current_model):
            smaller.append(m["name"])

    if not smaller:
        return None, []

    next_biggest = smaller[0]
    return next_biggest, smaller


UNICODE_PROMPT_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("→", "->"),
    ("←", "<-"),
    ("⇒", "=>"),
    ("⇐", "<="),
    ("↔", "<->"),
    ("—", "--"),
    ("–", "-"),  # noqa: RUF001
    ("“", '"'),
    ("”", '"'),
    ("‘", "'"),  # noqa: RUF001
    ("’", "'"),  # noqa: RUF001
    ("…", "..."),
    ("•", "*"),
    ("≤", "<="),
    ("≥", ">="),
    ("≠", "!="),
    ("≈", "~="),
)


def sanitize_prompt_for_ollama(text: str) -> str:
    """Normalizes Unicode characters that can cause Ollama's model runner on Windows to crash."""
    if not text:
        return text
    for old, new in UNICODE_PROMPT_REPLACEMENTS:
        text = text.replace(old, new)
    return text


def _normalize_ollama_tag(name: str) -> str:
    """Normalize an Ollama model name so implicit `:latest` tags compare equal."""
    n = name.strip().lower()
    return n if ":" in n else f"{n}:latest"


# Models whose Ollama GPU runner repeatedly aborted with "token repeat limit reached"
# and recovered on CPU (`num_gpu: 0`). Keyed by `(base_url, normalized_model)` ->
# monotonic expiry timestamp so subsequent cards reuse the warm CPU runner instead of
# thrashing GPU unload/reload cycles on every review.
_CPU_FALLBACK_TTL_SECONDS = 15 * 60.0
_CPU_FALLBACK_UNTIL: dict[tuple[str, str], float] = {}


def _is_token_repeat_error(detail: str) -> bool:
    low = (detail or "").lower()
    return "token repeat" in low or "repeat limit reached" in low


def _is_cuda_kernel_corruption_error(detail: str) -> bool:
    """CUDA runtime/kernel faults (not VRAM OOM) that CPU fallback can bypass."""
    low = (detail or "").lower()
    if any(oom in low for oom in ("out of memory", "cudamalloc", "unable to allocate", "memory layout")):
        return False
    return "illegal memory access" in low or "cuda error: unknown error" in low


_ACTIVE_AGY_FEATURE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "_ACTIVE_AGY_FEATURE", default=None
)


@contextlib.contextmanager
def antigravity_feature_scope(feature: str):
    """Tag all nested `agy` CLI invocations in this async task with a feature slug."""
    token = _ACTIVE_AGY_FEATURE.set(feature)
    try:
        yield
    finally:
        _ACTIVE_AGY_FEATURE.reset(token)


_LAST_OLLAMA_MODEL_BY_URL: dict[str, str] = {}


class GradingService:
    def __init__(
        self,
        model: str | None = None,
        escalation_model: str | None = None,
        base_url: str | None = None,
        *,
        allow_antigravity: bool = False,
        user_id: uuid.UUID | None = None,
        default_feature: str = "assistant",
    ) -> None:
        self.allow_antigravity = allow_antigravity
        self.model = resolve_model(model, allow_antigravity=allow_antigravity)
        self.escalation_model = escalation_model or settings.escalation_grading_model
        self.base_url = (base_url or settings.ollama_base_url).rstrip("/")
        self.user_id = user_id
        self.default_feature = default_feature
        self.last_used_model: str | None = None
        self.last_usage: dict[str, Any] | None = None

    @classmethod
    def for_user(
        cls,
        user: Any | None,
        requested_model: str | None = None,
        *,
        escalation_model: str | None = None,
        base_url: str | None = None,
    ) -> GradingService:
        """Build a GradingService scoped to `user`'s Antigravity authorization."""
        authorized = is_antigravity_authorized(user)
        if requested_model and is_antigravity_model(requested_model) and not authorized:
            from fastapi import HTTPException, status

            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Antigravity subscription models are only available for authorized owner accounts.",
            )
        candidate = requested_model or getattr(user, "grading_model", None)
        resolved = resolve_model(candidate, allow_antigravity=authorized)
        resolved_escalation = (
            resolve_model(escalation_model, allow_antigravity=authorized)
            if escalation_model is not None
            else resolved
        )
        raw_uid = getattr(user, "id", None) if user is not None else None
        uid = raw_uid if isinstance(raw_uid, uuid.UUID) else None
        return cls(
            model=resolved,
            escalation_model=resolved_escalation,
            base_url=base_url,
            allow_antigravity=authorized,
            user_id=uid,
        )

    # ── transport ───────────────────────────────────────────────────────────

    async def _evict_other_ollama_models(self, target_model: str) -> None:
        """Unload any other Ollama models currently in VRAM before loading target_model."""
        from app.services.llm_client import _is_httpx_mocked

        target_norm = _normalize_ollama_tag(target_model)
        if not _is_httpx_mocked(httpx) and _LAST_OLLAMA_MODEL_BY_URL.get(self.base_url) == target_norm:
            return
        try:
            async with borrow_http_client(
                timeout=3.0,
                trust_env=ollama_trust_env(self.base_url),
                httpx_module=httpx,
            ) as client:
                ps_resp = await client.get(f"{self.base_url}/api/ps")
                if ps_resp.status_code != 200:
                    return
                ps_models = ps_resp.json().get("models", [])
                for pm in ps_models:
                    pm_name = pm.get("name") or pm.get("model") or ""
                    if not pm_name or _normalize_ollama_tag(pm_name) == target_norm:
                        continue
                    with contextlib.suppress(Exception):
                        await client.post(
                            f"{self.base_url}/api/generate",
                            json={"model": pm_name, "keep_alive": 0},
                        )
            _LAST_OLLAMA_MODEL_BY_URL[self.base_url] = target_norm
        except Exception:
            return

    async def _generate_ollama(
        self,
        prompt: str,
        model: str,
        schema: dict | None = None,
        **kwargs: Any,
    ) -> str:
        await self._evict_other_ollama_models(model)
        num_ctx = kwargs.get("num_ctx") or settings.ollama_num_ctx
        keep_alive = kwargs.get("keep_alive") or settings.ollama_keep_alive
        clean_prompt = sanitize_prompt_for_ollama(prompt)
        is_qwen3 = "qwen3" in model.lower()
        options: dict[str, Any] = {
            # Ollama silently drops the *start* of an over-long prompt —
            # the instructions — so this must fit the longest prompt.
            "num_ctx": num_ctx,
            # Greedy decoding on every call: Ollama's default temperature
            # samples, so the same answer could get a different grade.
            "temperature": 0,
            # Note: repeat_penalty > 1.0 on Qwen 3/3.5 hybrid attention runners
            # can suppress stop tokens and trigger "token repeat limit reached".
            "repeat_penalty": 1.0 if is_qwen3 else 1.1,
        }
        if kwargs.get("num_predict") is not None:
            options["num_predict"] = int(kwargs["num_predict"])

        payload: dict[str, Any] = {
            "model": model,
            "prompt": clean_prompt,
            "stream": False,
            "keep_alive": keep_alive,
            # Disable hidden thinking tokens for reasoning-capable models (e.g. Qwen 3.5):
            # with greedy decoding (temperature=0), small thinking models can enter
            # repetitive <think> loops and abort with "prediction aborted, token repeat limit reached".
            "think": False,
            "options": options,
        }
        # Note: We intentionally avoid setting payload["format"] = "json" for Ollama.
        # Ollama's GBNF grammar constraint engine causes local models (e.g. Qwen 2.5/3.5)
        # to freeze, loop on tokens, or abort with "prediction aborted, token repeat limit reached".
        # All prompts already request JSON explicitly, and parse_json() extracts JSON tolerantly.

        last_exc: Exception | None = None
        saw_repeat_abort = False
        think_dropped = False
        cpu_cache_key = (self.base_url, _normalize_ollama_tag(model))
        start_on_cpu = _CPU_FALLBACK_UNTIL.get(cpu_cache_key, 0.0) > time.monotonic()

        # Recovery ladder when Ollama aborts with "prediction aborted, token repeat limit reached":
        #   0: GPU /api/generate (greedy, deterministic) — or warm CPU if recently demoted
        #   1: /api/generate with stochastic sampling (breaks genuine greedy loops)
        #   2: unload runner (keep_alive=0) + /api/chat (clears stale KV cache / template state)
        #   3: unload GPU runner + CPU /api/generate (num_gpu=0; bypasses CUDA/Flash-Attention logit corruption)
        #   4: CPU /api/chat (num_gpu=0 + stochastic sampling; last-resort persistence on same model)
        max_attempts = 5
        attempt = 0
        while attempt < max_attempts:
            try:
                cur_payload = json.loads(json.dumps(payload))
                endpoint = f"{self.base_url}/api/generate"
                use_cpu_fallback = start_on_cpu
                unload_before_call = False

                if start_on_cpu:
                    cur_payload["options"]["num_gpu"] = 0

                if attempt == 1:
                    if saw_repeat_abort or is_qwen3:
                        cur_payload["options"]["repeat_penalty"] = 1.0 if is_qwen3 else 1.15
                        if not is_qwen3:
                            cur_payload["options"]["repeat_last_n"] = 64
                        cur_payload["options"]["temperature"] = 0.4
                        cur_payload["options"]["top_p"] = 0.9
                    else:
                        cur_payload["options"]["temperature"] = 0.2
                        cur_payload["options"]["repeat_penalty"] = 1.15
                elif attempt == 2 and saw_repeat_abort:
                    unload_before_call = True
                    endpoint = f"{self.base_url}/api/chat"
                    chat_opts = cur_payload["options"]
                    chat_opts["repeat_penalty"] = 1.0 if is_qwen3 else 1.15
                    if not is_qwen3:
                        chat_opts["repeat_last_n"] = 64
                    chat_opts["temperature"] = 0.5
                    chat_opts["top_p"] = 0.9
                    cur_payload = {
                        "model": model,
                        "messages": [{"role": "user", "content": clean_prompt}],
                        "stream": False,
                        "keep_alive": keep_alive,
                        "options": chat_opts,
                    }
                    if "think" in payload:
                        cur_payload["think"] = payload["think"]
                elif attempt == 3 and saw_repeat_abort:
                    # Ollama's CUDA / Flash-Attention runner can corrupt logits on some
                    # GPU/driver/model combinations (emitting 100+ identical characters from
                    # token 0 until the repeat guard aborts). Running on CPU (num_gpu=0)
                    # bypasses the broken GPU kernel while keeping the user's chosen model.
                    use_cpu_fallback = True
                    unload_before_call = not start_on_cpu
                    cur_payload["options"]["num_gpu"] = 0
                    cur_payload["options"]["temperature"] = 0
                    cur_payload["options"]["repeat_penalty"] = 1.0 if is_qwen3 else 1.1
                    log.warning(
                        "Ollama model '%s' repeatedly hit token repeat limit on GPU; "
                        "retrying on CPU (num_gpu=0) to complete generation.",
                        model,
                    )
                elif attempt == 4 and saw_repeat_abort:
                    use_cpu_fallback = True
                    endpoint = f"{self.base_url}/api/chat"
                    chat_opts = cur_payload["options"]
                    chat_opts["num_gpu"] = 0
                    chat_opts["repeat_penalty"] = 1.0 if is_qwen3 else 1.2
                    if not is_qwen3:
                        chat_opts["repeat_last_n"] = 64
                    chat_opts["temperature"] = 0.45
                    chat_opts["top_p"] = 0.9
                    cur_payload = {
                        "model": model,
                        "messages": [{"role": "user", "content": clean_prompt}],
                        "stream": False,
                        "keep_alive": keep_alive,
                        "options": chat_opts,
                    }
                    if "think" in payload:
                        cur_payload["think"] = payload["think"]

                client_timeout = 120.0 if use_cpu_fallback else 60.0
                async with borrow_http_client(
                    timeout=client_timeout,
                    trust_env=ollama_trust_env(self.base_url),
                    httpx_module=httpx,
                ) as client:
                    if unload_before_call:
                        with contextlib.suppress(Exception):
                            await client.post(
                                f"{self.base_url}/api/generate",
                                json={"model": model, "keep_alive": 0},
                            )
                    resp = await client.post(endpoint, json=cur_payload)
                    resp.raise_for_status()
                    data = resp.json()
                    text = (
                        (data.get("message") or {}).get("content", "")
                        if endpoint.endswith("/api/chat")
                        else data.get("response", "")
                    )
                    if not text.strip() and saw_repeat_abort and attempt + 1 < max_attempts:
                        last_exc = RuntimeError(f"Ollama returned empty output on recovery attempt {attempt}")
                        attempt += 1
                        await asyncio.sleep(0.25)
                        continue
                    if use_cpu_fallback and not start_on_cpu:
                        _CPU_FALLBACK_UNTIL[cpu_cache_key] = time.monotonic() + _CPU_FALLBACK_TTL_SECONDS
                    self.last_used_model = model
                    return text
            except httpx.ConnectError as exc:
                raise GradingUnavailable(
                    f"Could not connect to Ollama at {self.base_url}. Make sure Ollama is running (`ollama run {model}`)."
                ) from exc
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    raise GradingUnavailable(
                        f"Model '{model}' not found in Ollama. Run: ollama pull {model}"
                    ) from exc
                err_detail = ""
                try:
                    err_body = exc.response.json()
                    err_detail = err_body.get("error") or exc.response.text
                except Exception:
                    err_detail = exc.response.text

                # If an older Ollama version or model rejects the `think` parameter,
                # drop it and retry immediately without consuming the retry budget.
                if (
                    exc.response.status_code == 400
                    and "think" in (err_detail or "").lower()
                    and "think" in payload
                    and not think_dropped
                ):
                    payload.pop("think", None)
                    think_dropped = True
                    last_exc = exc
                    continue

                if _is_token_repeat_error(err_detail):
                    saw_repeat_abort = True
                    last_exc = exc
                    attempt += 1
                    if start_on_cpu and attempt == 3:
                        attempt = 4
                    await asyncio.sleep(0.25)
                    continue

                # Non-OOM CUDA kernel faults (e.g. illegal memory access during GPU
                # prefill/recovery) can be bypassed immediately by jumping to CPU.
                if _is_cuda_kernel_corruption_error(err_detail) and not use_cpu_fallback:
                    saw_repeat_abort = True
                    last_exc = exc
                    attempt = max(attempt + 1, 3)
                    await asyncio.sleep(0.25)
                    continue

                # If this is a VRAM / out of memory error, don't sleep & retry the exact same failing model
                if is_memory_or_vram_error(err_detail or exc):
                    raise GradingUnavailable(f"Ollama generation failed: {err_detail or exc}") from exc

                last_exc = exc
                if attempt >= 1 and not saw_repeat_abort:
                    break
                attempt += 1
                await asyncio.sleep(0.5 * attempt)
            except Exception as exc:
                if is_memory_or_vram_error(exc):
                    raise
                last_exc = exc
                if attempt >= 1 and not saw_repeat_abort:
                    break
                attempt += 1
                await asyncio.sleep(0.5 * attempt)

        if start_on_cpu:
            _CPU_FALLBACK_UNTIL.pop(cpu_cache_key, None)

        if last_exc:
            detail = str(last_exc)
            if isinstance(last_exc, httpx.HTTPStatusError):
                try:
                    detail = last_exc.response.json().get("error", last_exc.response.text)
                except Exception:
                    detail = last_exc.response.text or str(last_exc)
            raise GradingUnavailable(f"Ollama generation failed: {detail}") from last_exc
        return ""

    async def _generate_antigravity(
        self,
        prompt: str,
        model: str,
        schema: dict | None = None,
        **kwargs: Any,
    ) -> str:
        """Invoke the local `agy` CLI in non-interactive print mode on the user's subscription."""
        if not self.allow_antigravity:
            raise GradingUnavailable("Antigravity subscription is not authorized for this account.")
        exe = resolve_antigravity_executable()
        if not exe:
            raise GradingUnavailable(
                "Antigravity CLI ('agy') was not found. Install Antigravity CLI and run `agy` once to sign in."
            )

        timeout_sec = max(15.0, float(kwargs.get("timeout_seconds") or settings.antigravity_timeout_seconds))
        cli_slug = strip_antigravity_prefix(model)
        raw_schema = schema or kwargs.get("response_schema")
        norm_schema = _to_standard_json_schema(raw_schema) if isinstance(raw_schema, dict) else None

        preamble = (
            "Respond directly using only the prompt below. "
            "Do not inspect workspace files or run terminal commands.\n\n"
        )
        full_prompt = f"{preamble}{sanitize_prompt_for_ollama(prompt)}"
        # Guard against Windows CreateProcess 32k command-line limits on giant passages,
        # preserving both top preamble and tail output/schema instructions.
        if len(full_prompt) > 28000:
            full_prompt = (
                full_prompt[:14000]
                + "\n\n... [middle truncated] ...\n\n"
                + full_prompt[-13950:]
            )

        cli_model, cli_effort = split_antigravity_model_and_effort(cli_slug)
        cmd: list[str] = [
            exe,
            "-p",
            full_prompt,
            "--model",
            cli_model,
        ]
        if cli_effort:
            cmd.extend(["--effort", cli_effort])
        cmd.extend([
            "--output-format",
            "json",
            "--disable-slash-commands",
            "--print-timeout",
            f"{int(timeout_sec)}s",
        ])
        if norm_schema is not None:
            cmd.extend(["--json-schema", json.dumps(norm_schema, separators=(",", ":"))])

        from app.services.antigravity_usage_service import (
            capture_pre_call_quota_snapshot,
            extract_agy_envelope_usage,
            record_antigravity_usage,
        )

        feature = str(
            kwargs.get("feature")
            or _ACTIVE_AGY_FEATURE.get()
            or self.default_feature
            or "assistant"
        )
        should_measure_quota = self.user_id is not None and not kwargs.get("skip_quota_probe")
        pre_quota = (
            await capture_pre_call_quota_snapshot(model)
            if should_measure_quota
            else None
        )
        envelope: dict[str, Any] | None = None
        elapsed_ms = 0
        for attempt in range(2):
            t_start = time.perf_counter()
            try:
                returncode, stdout_b, stderr_b = await _run_cli_subprocess(
                    cmd,
                    cwd=str(_antigravity_sandbox_dir()),
                    timeout=timeout_sec + 10.0,
                )
            except TimeoutError as exc:
                raise GradingUnavailable(
                    f"Antigravity CLI timed out after {int(timeout_sec)}s on '{cli_slug}'."
                ) from exc
            except OSError as exc:
                raise GradingUnavailable(f"Failed to launch Antigravity CLI ('{exe}'): {exc}") from exc
            elapsed_ms = max(1, round((time.perf_counter() - t_start) * 1000.0))

            stdout = stdout_b.decode("utf-8", errors="replace").strip()
            stderr = stderr_b.decode("utf-8", errors="replace").strip()

            envelope = None
            for line in reversed(stdout.splitlines()):
                line = line.strip()
                if not line.startswith("{"):
                    continue
                try:
                    candidate = json.loads(line)
                    if isinstance(candidate, dict) and ("status" in candidate or "response" in candidate):
                        envelope = candidate
                        break
                except json.JSONDecodeError:
                    continue

            if envelope is None and stdout:
                try:
                    candidate = json.loads(stdout)
                    if isinstance(candidate, dict):
                        envelope = candidate
                except json.JSONDecodeError:
                    envelope = None

            if returncode != 0 or (envelope is not None and envelope.get("status") != "SUCCESS"):
                err_msg = (
                    (envelope.get("error") if isinstance(envelope, dict) else None)
                    or stderr
                    or stdout
                    or f"agy exited with code {returncode}"
                )
                lowered = str(err_msg).lower()
                if any(tok in lowered for tok in ("auth", "login", "sign in", "credential", "unauthenticated")):
                    raise GradingUnavailable(
                        f"Antigravity CLI requires sign-in ({err_msg}). Run `agy` in a terminal once with your Antigravity subscription."
                    )
                is_non_retryable = "invalid model" in lowered or "not recognized as a known model" in lowered
                if attempt == 0 and not is_non_retryable:
                    await asyncio.sleep(1.0)
                    continue
                if envelope is not None and extract_agy_envelope_usage(envelope, elapsed_ms)["total_tokens"] > 0:
                    self.last_usage = await record_antigravity_usage(
                        user_id=self.user_id,
                        model=model,
                        feature=feature,
                        envelope=envelope,
                        elapsed_ms=elapsed_ms,
                        status="error",
                        pre_quota_snapshot=pre_quota,
                        measure_quota_delta=should_measure_quota,
                    )
                raise GradingUnavailable(f"Antigravity CLI generation failed: {err_msg}")
            break

        self.last_used_model = model
        self.last_usage = await record_antigravity_usage(
            user_id=self.user_id,
            model=model,
            feature=feature,
            envelope=envelope,
            elapsed_ms=elapsed_ms,
            status="ok",
            pre_quota_snapshot=pre_quota,
            measure_quota_delta=should_measure_quota,
        )
        if envelope is not None:
            if norm_schema is not None and isinstance(envelope.get("structured_output"), (dict, list)):
                return json.dumps(envelope["structured_output"])
            return str(envelope.get("response") or "")
        return stdout

    async def _call_ollama(self, system_prompt: str, user_prompt: str, **kwargs: Any) -> str:
        """Compatibility helper for two-part (system, user) callers; routes via _generate."""
        combined = f"{system_prompt.strip()}\n\n{user_prompt.strip()}" if system_prompt else user_prompt
        return await self._generate(combined, model=self.model, **kwargs)

    async def _generate(
        self,
        prompt: str,
        model: str | None = None,
        schema: dict | None = None,
        thinking_budget: int | None = None,
        allow_smaller_model: bool = False,
        **kwargs: Any,
    ) -> str:
        target_model = resolve_model(model or self.model, allow_antigravity=self.allow_antigravity)
        self.last_used_model = target_model
        active_schema = schema or kwargs.get("response_schema")
        if is_antigravity_model(target_model):
            return await self._generate_antigravity(
                prompt,
                model=target_model,
                schema=active_schema,
                **kwargs,
            )
        try:
            return await self._generate_ollama(
                prompt,
                model=target_model,
                schema=active_schema,
                **kwargs,
            )
        except Exception as exc:
            # Check if this failure is caused by VRAM or host memory exhaustion
            if is_memory_or_vram_error(exc):
                next_model, smaller_models = await find_local_fallback_models(self.base_url, target_model)
                log.warning(
                    "Ollama model '%s' hit VRAM/memory limit (%s). Fallback model: %s, all smaller: %s",
                    target_model,
                    exc,
                    next_model,
                    smaller_models,
                )
                if allow_smaller_model and next_model:
                    log.info("Auto-falling back to next biggest local model: %s", next_model)
                    self.last_used_model = next_model
                    return await self._generate_ollama(
                        prompt,
                        model=next_model,
                        schema=active_schema,
                        **kwargs,
                    )
                else:
                    clean_msg = str(exc)
                    if hasattr(exc, "__cause__") and exc.__cause__:
                        cause_str = str(exc.__cause__)
                        if "cudaMalloc failed" in cause_str or "out of memory" in cause_str:
                            clean_msg = cause_str
                    raise VramExhaustedError(
                        message=f"Local model '{target_model}' ran out of GPU VRAM / host memory: {clean_msg}",
                        failed_model=target_model,
                        fallback_model=next_model,
                        available_models=smaller_models,
                    ) from exc
            raise

    # ── grading (§4.1) ──────────────────────────────────────────────────────

    async def grade(
        self,
        front: str,
        back: str,
        user_answer: str,
        profile: str = "short_answer",
        card_type: str = "basic",
        test_code: str | None = None,
        previous_weaknesses: list[str] | None = None,
        model: str | None = None,
        allow_smaller_model: bool = False,
        num_ctx: int | None = None,
        execution_summary: str | None = None,
        tests_execution_summary: str | None = None,
        grade_scope: str = "default",
        reference_tests: str | None = None,
        custom_rubric: str | None = None,
    ) -> dict:
        prompt = build_prompt(
            profile,
            front=front,
            back=back,
            user_answer=user_answer,
            card_type=card_type,
            test_code=test_code,
            previous_weaknesses=previous_weaknesses,
            execution_summary=execution_summary,
            tests_execution_summary=tests_execution_summary,
            grade_scope=grade_scope,
            reference_tests=reference_tests,
            custom_rubric=custom_rubric,
        )
        target_model = model or self.model
        extra_kwargs: dict[str, Any] = {}
        if num_ctx is not None:
            extra_kwargs["num_ctx"] = num_ctx
        active_schema = BOTH_SCORE_SCHEMA if grade_scope == "solution_and_tests" else SCORE_SCHEMA
        with antigravity_feature_scope("grading"):
            if allow_smaller_model:
                raw = await self._generate(prompt, target_model, active_schema, allow_smaller_model=True, **extra_kwargs)
            else:
                raw = await self._generate(prompt, target_model, active_schema, **extra_kwargs)
        parsed = parse_json(raw)
        if grade_scope == "solution_and_tests":
            return _normalize_dual_result(parsed)
        return _normalize_result(parsed)

    async def grade_with_escalation(
        self,
        front: str,
        back: str,
        user_answer: str,
        profile: str = "short_answer",
        card_type: str = "basic",
        test_code: str | None = None,
        previous_weaknesses: list[str] | None = None,
        model: str | None = None,
        allow_smaller_model: bool = False,
        force_escalate: bool = False,
        num_ctx: int | None = None,
        execution_summary: str | None = None,
        tests_execution_summary: str | None = None,
        grade_scope: str = "default",
        reference_tests: str | None = None,
        custom_rubric: str | None = None,
    ) -> dict:
        """§4.2 escalation: a disputed card or a math/code profile goes straight
        to the escalation model; a low-confidence grade is retried on it.

        A no-op when the escalation model is the grading model (the default),
        or when an Antigravity subscription model is explicitly chosen (never
        falls down to local Ollama on code/math profiles). If the escalation
        model isn't pulled, the grading model's answer is kept rather than lost.
        """
        primary_model = model or self.model

        async def grade_on(m: str) -> dict:
            grade_kwargs: dict[str, Any] = {
                "test_code": test_code,
                "previous_weaknesses": previous_weaknesses,
                "model": m,
                "allow_smaller_model": allow_smaller_model,
                "num_ctx": num_ctx,
                "execution_summary": execution_summary,
            }
            if tests_execution_summary is not None:
                grade_kwargs["tests_execution_summary"] = tests_execution_summary
            if grade_scope != "default":
                grade_kwargs["grade_scope"] = grade_scope
            if reference_tests is not None:
                grade_kwargs["reference_tests"] = reference_tests
            if custom_rubric is not None and custom_rubric.strip():
                grade_kwargs["custom_rubric"] = custom_rubric
            result = await self.grade(
                front,
                back,
                user_answer,
                profile,
                card_type,
                **grade_kwargs,
            )
            used_model = self.last_used_model or m
            escalated = m != primary_model
            result["model_used"] = used_model
            result["escalated"] = escalated
            if grade_scope == "solution_and_tests":
                for axis in ("solution", "tests"):
                    if isinstance(result.get(axis), dict):
                        result[axis]["model_used"] = used_model
                        result[axis]["escalated"] = escalated
            return result

        can_escalate = (not is_antigravity_model(primary_model)) and (self.escalation_model != primary_model)
        if can_escalate and (force_escalate or profile in ALWAYS_ESCALATE):
            return await grade_on(self.escalation_model)

        result = await grade_on(primary_model)
        if can_escalate and result["confidence"] < settings.grading_confidence_threshold:
            try:
                return await grade_on(self.escalation_model)
            except GradingUnavailable as exc:
                log.warning(
                    "Escalation model '%s' unavailable (%s); keeping primary model '%s' result",
                    self.escalation_model,
                    exc.message,
                    primary_model,
                )
        return result

    # ── IR card generation (§8.3) — reuses this same client ─────────────────

    async def generate_cards(
        self,
        passage: str,
        max_cards: int = 5,
        model: str | None = None,
        thinking_budget: int | None = None,
    ) -> list[dict]:
        with antigravity_feature_scope("card_generation"):
            raw = await self._generate(
                CARD_GEN_PROMPT.format(passage=passage[:8000], max_cards=max_cards),
                model or self.model,
                thinking_budget=thinking_budget,
            )
        data = parse_json(raw)
        cards = data.get("cards") if isinstance(data, dict) else None
        if not isinstance(cards, list):
            raise GradingUnavailable("card generation returned no cards")
        out = [_normalize_generated_card(c) for c in cards[:max_cards] if isinstance(c, dict)]
        return [c for c in out if c["front"] or c["cloze_text"]]

    async def generate_cards_with_citations(
        self,
        passage: str,
        locator: str,
        max_cards: int = 5,
        model: str | None = None,
        thinking_budget: int | None = None,
    ) -> list[dict]:
        """Cards from a document passage, each carrying the span it came from.

        The quote is *checked* against the passage rather than trusted: a
        citation the reader can't find in the source is worse than none, so an
        ungrounded quote is kept but flagged, and the UI falls back to showing
        the real passage instead of a sentence the model may have invented.
        """
        with antigravity_feature_scope("card_generation"):
            raw = await self._generate(
                DOC_CARD_GEN_PROMPT.format(
                    passage=passage[:8000], max_cards=max_cards, locator=locator or "this document"
                ),
                model or self.model,
                thinking_budget=thinking_budget,
            )
        data = parse_json(raw)
        cards = data.get("cards") if isinstance(data, dict) else None
        if not isinstance(cards, list):
            raise GradingUnavailable("card generation returned no cards")

        out = []
        for c in cards[:max_cards]:
            if not isinstance(c, dict):
                continue
            item = _normalize_generated_card(c)
            quote = str(c.get("quote", "")).strip()
            item["quote"] = quote
            item["quote_verified"] = quote_is_grounded(quote, passage)
            item["locator"] = locator
            out.append(item)
        return [c for c in out if c["front"] or c["cloze_text"]]

    # ── Learn & Practice lessons ────────────────────────────────────────────

    async def generate_lesson(
        self,
        front: str,
        back: str,
        passages: list[str],
        max_words: int = 380,
        model: str | None = None,
        difficulty: str = "medium",
    ) -> dict:
        """A short lesson teaching the idea a card tests, from its citations.

        Grounded the same way card generation is: the passages are the only
        permitted source. Teaching material that quietly invents an
        explanation is worse than none, because the user has no reason to
        doubt it — they are reading it precisely because they don't know the
        material yet.
        """
        if not passages:
            raise GradingUnavailable("no source passages to teach from")
        joined = "\n\n---\n\n".join(p.strip() for p in passages if p and p.strip())[:8000]
        card_lang = _detect_card_language(front, back)
        lang_directive = (
            "\n\nIMPORTANT: This flashcard is in Spanish (español). "
            "Write BOTH 'lesson' and ALL 'key_points' 100% in Spanish (español). "
            "Do NOT write in English."
            if card_lang == "es"
            else ""
        )
        difficulty_guide = LESSON_DIFFICULTY_GUIDES.get(
            (difficulty or "medium").strip().lower(),
            LESSON_DIFFICULTY_GUIDES["medium"],
        )
        base_prompt = (
            LESSON_PROMPT.format(
                front=front,
                back=back,
                passages=joined,
                max_words=max_words,
            )
            + f"\n\n{difficulty_guide}"
            + lang_directive
        )
        with antigravity_feature_scope("lesson"):
            raw = await self._generate(base_prompt, model or self.model)
            try:
                data = parse_json(raw)
            except GradingUnavailable:
                # Retry once if the model returned truncated/unparseable JSON
                raw = await self._generate(base_prompt, model or self.model)
                data = parse_json(raw)
            lesson = str(data.get("lesson", "")).strip() if isinstance(data, dict) else ""
            if not lesson:
                raise GradingUnavailable("lesson generation returned nothing")
            points = [str(p).strip() for p in (data.get("key_points") or []) if str(p).strip()]

            # If a non-English (e.g. Spanish) card received an English lesson/takeaways from a local model,
            # retry once with an explicit language correction so cached lessons stay in the card's language.
            if card_lang == "es" and (_looks_english(lesson) or _looks_english(" ".join(points))):
                retry_prompt = (
                    base_prompt
                    + "\n\nCORRECCIÓN OBLIGATORIA DE IDIOMA: Tu respuesta anterior estuvo en inglés, "
                    "pero la tarjeta está en ESPAÑOL. Reescribe TODO el JSON ('lesson' y 'key_points') "
                    "estrictamente en ESPAÑOL, sin ninguna palabra en inglés."
                )
                try:
                    raw_es = await self._generate(retry_prompt, model or self.model)
                    data_es = parse_json(raw_es)
                    if isinstance(data_es, dict):
                        lesson_es = str(data_es.get("lesson", "")).strip()
                        points_es = [str(p).strip() for p in (data_es.get("key_points") or []) if str(p).strip()]
                        if lesson_es and not _looks_english(lesson_es):
                            lesson = lesson_es
                        if points_es and not _looks_english(" ".join(points_es)):
                            points = points_es
                except Exception:
                    pass

            # Guard against small local models returning only 1-2 takeaways by requesting
            # a fuller breakdown when fewer than 3 key points are produced.
            if len(points) < 3:
                enrich_prompt = (
                    "Extract 3 to 6 concise, distinct, concrete key takeaways (each one line) "
                    "covering EVERY major concept, branch, term, and exception in the material below. "
                    "Write in the same language as the question/answer. Never return fewer than 3 items "
                    "if multiple facts or parts are present.\n\n"
                    f"Question: {front}\n"
                    f"Expected answer: {back}\n"
                    f"Lesson:\n{lesson}\n\n"
                    f"Source passage(s):\n{joined[:4000]}\n\n"
                    'Respond with ONLY a JSON object: {"key_points": ["point 1", "point 2", "point 3"]}'
                    + lang_directive
                )
                try:
                    raw_kp = await self._generate(enrich_prompt, model or self.model)
                    kp_data = parse_json(raw_kp)
                    if isinstance(kp_data, dict):
                        enriched = [
                            str(p).strip()
                            for p in (kp_data.get("key_points") or [])
                            if str(p).strip()
                        ]
                        if len(enriched) > len(points) and not (
                            card_lang == "es" and _looks_english(" ".join(enriched))
                        ):
                            points = enriched
                except Exception:
                    pass

        # Deterministic fallback: if still < 3 points, supplement from structured lines
        # in the expected answer or distinct sentences from the generated lesson.
        if len(points) < 3:
            seen_lower = {p.lower() for p in points}
            candidates: list[str] = []
            for raw_line in back.splitlines():
                cleaned = re.sub(r"^[├└│─\s•*\-]+", "", raw_line).strip()
                if cleaned and len(cleaned) >= 12:
                    candidates.append(cleaned)
            for sent in re.split(r"(?<=[.!?])\s+", lesson):
                s_clean = sent.strip()
                if s_clean and len(s_clean) >= 20:
                    candidates.append(s_clean)
            for cand in candidates:
                if len(points) >= 4:
                    break
                if cand.lower() not in seen_lower and not any(
                    cand.lower() in ex or ex in cand.lower() for ex in seen_lower
                ):
                    points.append(cand)
                    seen_lower.add(cand.lower())

        return {
            "lesson": lesson,
            "key_points": points[:8],
        }

    # ── Socratic AI Guide & Targeted Weakness Hint ───────────────────────────

    async def generate_weakness_hint(
        self,
        front: str,
        back: str,
        active_weaknesses: list[str],
        model: str | None = None,
        allow_smaller_model: bool = True,
    ) -> dict:
        """Generates a targeted diagnostic hint based on prior recorded weaknesses."""
        if not active_weaknesses:
            return {
                "hint": "No prior weaknesses recorded for this card. Focus on recalling the core principles and key definitions.",
                "has_past_weaknesses": False,
            }

        card_lang = _detect_card_language(front, back)
        lang_directive = (
            "\n\nIMPORTANT: This card is in Spanish (español). Write 'hint' 100% in Spanish (español)."
            if card_lang == "es"
            else ""
        )
        weaknesses_text = "\n".join(f"- {w}" for w in active_weaknesses[:8])
        hint_prompt = (
            WEAKNESS_HINT_PROMPT.format(
                front=front,
                back=back,
                weaknesses_text=weaknesses_text,
            )
            + lang_directive
        )
        with antigravity_feature_scope("weakness_hint"):
            raw = await self._generate(
                hint_prompt,
                model or self.model,
                schema={"type": "OBJECT", "properties": {"hint": {"type": "STRING"}}, "required": ["hint"]},
                allow_smaller_model=allow_smaller_model,
            )
            data = parse_json(raw)
            hint = str(data.get("hint", "")).strip() if isinstance(data, dict) else ""
            if card_lang == "es" and hint and _looks_english(hint):
                try:
                    raw_es = await self._generate(
                        hint_prompt + "\n\nRESPONDE ESTRICTAMENTE EN ESPAÑOL.",
                        model or self.model,
                        schema={"type": "OBJECT", "properties": {"hint": {"type": "STRING"}}, "required": ["hint"]},
                        allow_smaller_model=allow_smaller_model,
                    )
                    data_es = parse_json(raw_es)
                    hint_es = str(data_es.get("hint", "")).strip() if isinstance(data_es, dict) else ""
                    if hint_es and not _looks_english(hint_es):
                        hint = hint_es
                except Exception:
                    pass
        if not hint:
            hint = (
                f"Presta atención a tus dificultades anteriores: {', '.join(active_weaknesses[:2])}."
                if card_lang == "es"
                else f"Focus on avoiding your past stumbling blocks: {', '.join(active_weaknesses[:2])}."
            )

        if leaks_reference_answer(back, hint):
            log.warning("weakness hint leaked reference answer; substituting generic reminder")
            hint = (
                f"Ten en cuenta tu dificultad anterior con: {active_weaknesses[0]}."
                if card_lang == "es"
                else f"Keep in mind your previous difficulty with: {active_weaknesses[0]}."
            )

        return {
            "hint": hint,
            "has_past_weaknesses": True,
        }

    @staticmethod
    def _format_work_section(
        user_code: str | None = None,
        test_code: str | None = None,
        execution_summary: str | None = None,
    ) -> str:
        parts: list[str] = []
        if user_code and user_code.strip():
            parts.append(f"Student's current implementation draft:\n```\n{user_code.strip()[:4500]}\n```")
        if test_code and test_code.strip():
            parts.append(f"Student's current unit tests:\n```\n{test_code.strip()[:3000]}\n```")
        if execution_summary and execution_summary.strip():
            parts.append(f"Latest test / runtime output:\n{execution_summary.strip()[:2500]}")
        return ("\n" + "\n\n".join(parts) + "\n") if parts else "\n"

    async def ask_socratic_question(
        self,
        front: str,
        back: str,
        history: list[tuple[str, str]],
        latest: str,
        active_weaknesses: list[str] | None = None,
        model: str | None = None,
        allow_smaller_model: bool = True,
        user_code: str | None = None,
        test_code: str | None = None,
        execution_summary: str | None = None,
    ) -> dict:
        """One turn of Socratic hinting: a diagnostic question, never the answer.

        The prompt is the first line of defense — instructed never to reveal
        ``back`` — but prompts are not guarantees, so the reply is also
        checked the same way §4.3 cross-checks a grade: if it echoes most of
        the reference answer's content words, it's swapped for a generic
        nudge rather than trusted and shown.
        """
        weakness_intro = ""
        if active_weaknesses:
            weakness_intro = (
                f"[Tutor note: The student had previous difficulty on this card with: "
                f"{'; '.join(active_weaknesses[:4])}]\n"
            )

        convo = "\n".join(
            f"{'Guide' if role == 'guide' else 'Student'}: {text}" for role, text in history[-12:]
        )
        full_convo = f"{weakness_intro}{convo}" if weakness_intro else convo
        work_section = self._format_work_section(
            user_code=user_code,
            test_code=test_code,
            execution_summary=execution_summary,
        )
        card_lang = _detect_card_language(front, back)
        lang_directive = (
            "\n\nIMPORTANT: This flashcard is in Spanish (español). "
            "Write 'message' 100% in Spanish (español) — never in English."
            if card_lang == "es"
            else ""
        )
        socratic_prompt = (
            SOCRATIC_PROMPT.format(
                front=front,
                back=back,
                work_section=work_section,
                history=full_convo or "(none yet)",
                latest=latest.strip() or "(the student hasn't replied yet — ask an opening question)",
            )
            + lang_directive
        )
        with antigravity_feature_scope("socratic_guide"):
            raw = await self._generate(
                socratic_prompt,
                model or self.model,
                allow_smaller_model=allow_smaller_model,
            )
            data = parse_json(raw)
            message = str(data.get("message", "")).strip() if isinstance(data, dict) else ""
            if not message:
                raise GradingUnavailable("guide returned no message")

            if card_lang == "es" and _looks_english(message):
                try:
                    raw_es = await self._generate(
                        socratic_prompt + "\n\nRESPONDE ESTRICTAMENTE EN ESPAÑOL.",
                        model or self.model,
                        allow_smaller_model=allow_smaller_model,
                    )
                    data_es = parse_json(raw_es)
                    msg_es = str(data_es.get("message", "")).strip() if isinstance(data_es, dict) else ""
                    if msg_es and not _looks_english(msg_es):
                        data = data_es
                        message = msg_es
                except Exception:
                    pass

        if leaks_reference_answer(back, message):
            log.warning("socratic guide reply echoed the reference answer; substituting a nudge")
            message = (
                "No demos todavía la respuesta completa: ¿qué parte del concepto ya tienes clara?"
                if card_lang == "es"
                else "Let's hold off on the full answer — what part of it are you already sure of?"
            )

        return {"message": message, "on_track": bool(isinstance(data, dict) and data.get("on_track"))}

    async def ask_socratic_line_hint(
        self,
        front: str,
        back: str,
        code: str,
        line_number: int,
        language: str = "typescript",
        model: str | None = None,
        allow_smaller_model: bool = True,
        test_code: str | None = None,
        execution_summary: str | None = None,
    ) -> dict:
        """Generates a targeted Socratic hint for a specific line of code in the IDE.

        Grounded in the canonical reference solution (``back``) and the student's
        preceding code, without ever leaking the actual line or solution verbatim.
        """
        lines = code.split("\n")
        total_lines = len(lines)
        clamped_line = max(1, min(line_number, max(1, total_lines)))

        current_line_text = lines[clamped_line - 1] if clamped_line <= total_lines else ""
        code_before = "\n".join(lines[: clamped_line - 1]) or "(no preceding code)"

        code_with_lines = "\n".join(
            f"{'--> ' if i + 1 == clamped_line else '    '}{i + 1}: {line}"
            for i, line in enumerate(lines)
        )
        work_section = self._format_work_section(
            test_code=test_code,
            execution_summary=execution_summary,
        )

        with antigravity_feature_scope("line_hint"):
            raw = await self._generate(
                SOCRATIC_LINE_HINT_PROMPT.format(
                    front=front,
                    back=back,
                    code_with_lines=code_with_lines,
                    line_number=clamped_line,
                    current_line_text=current_line_text or "(empty / cursor here)",
                    code_before=code_before,
                    work_section=work_section,
                ),
                model or self.model,
                allow_smaller_model=allow_smaller_model,
            )
        data = parse_json(raw)
        hint = str(data.get("hint", "")).strip() if isinstance(data, dict) else ""
        target_concept = str(data.get("target_concept", "")).strip() if isinstance(data, dict) else None

        if not hint:
            raise GradingUnavailable("Guide returned no hint for this line")

        def _leaks_code_line(reference_solution: str, text: str) -> bool:
            if leaks_reference_answer(reference_solution, text):
                return True
            for ref_line in reference_solution.split("\n"):
                stripped_line = ref_line.strip()
                if len(stripped_line) >= 6 and stripped_line in text:
                    return True
            return False

        if _leaks_code_line(back, hint):
            log.warning("Socratic line hint echoed reference answer code; substituting a pedagogical nudge")
            hint = f"Focus on line {clamped_line}: consider what operation or state change connects your previous setup to the expected return type."

        return {
            "hint": hint,
            "target_concept": target_concept,
            "line_number": clamped_line,
            "current_line_text": current_line_text,
        }

    @staticmethod
    def _format_grade_summary_for_discuss(grade_summary: dict | None) -> str:
        if not isinstance(grade_summary, dict) or not grade_summary:
            return ""
        parts: list[str] = []
        if grade_summary.get("score") is not None:
            grade_lbl = grade_summary.get("suggested_grade")
            suffix = f" ({grade_lbl})" if grade_lbl else ""
            parts.append(f"Overall Score: {grade_summary['score']}%{suffix}")
        if grade_summary.get("reasoning"):
            parts.append(f"Grader Reasoning: {str(grade_summary['reasoning']).strip()}")
        if grade_summary.get("solution_score") is not None:
            parts.append(f"Solution Score: {grade_summary['solution_score']}%")
        if grade_summary.get("solution_reasoning"):
            parts.append(f"Solution Reasoning: {str(grade_summary['solution_reasoning']).strip()}")
        if grade_summary.get("tests_score") is not None:
            parts.append(f"Tests Score: {grade_summary['tests_score']}%")
        if grade_summary.get("tests_reasoning"):
            parts.append(f"Tests Reasoning: {str(grade_summary['tests_reasoning']).strip()}")
        for key, label in (
            ("matched_points", "Matched Points"),
            ("missed_points", "Missed Points"),
            ("weaknesses", "Flagged Weaknesses"),
        ):
            items = grade_summary.get(key)
            if isinstance(items, list) and items:
                cleaned = [str(x).strip() for x in items[:8] if str(x).strip()]
                if cleaned:
                    parts.append(f"{label}: " + "; ".join(cleaned))
        return "\n".join(parts)[:1950]

    async def discuss_graded_answer(
        self,
        *,
        front: str,
        back: str,
        user_answer: str,
        question: str,
        history: list[tuple[str, str]] | None = None,
        reference_tests: str | None = None,
        test_code: str | None = None,
        execution_summary: str | None = None,
        grade_summary: dict | None = None,
        custom_rubric: str | None = None,
        card_memory: dict | None = None,
        allow_memory_edit: bool = False,
        model: str | None = None,
        allow_smaller_model: bool = False,
    ) -> dict:
        """Post-grading interactive Q&A about the student's submitted answer, tests, and score.

        When `allow_memory_edit` is True (explicit per-request opt-in), the model
        is given the card's current memory fields and may emit structured
        `memory_updates` to save/edit/remove hints for future reviews.
        """
        ref_tests_clean = (reference_tests or "").strip()
        reference_tests_section = (
            f"\n<reference_tests>\n```\n{ref_tests_clean[:4000]}\n```\n</reference_tests>\n"
            if ref_tests_clean
            else ""
        )
        test_code_clean = (test_code or "").strip()
        student_tests_section = (
            f"\n<student_tests>\n```\n{test_code_clean[:4000]}\n```\n</student_tests>\n"
            if test_code_clean
            else ""
        )
        exec_clean = (execution_summary or "").strip()
        execution_section = (
            f"\n<execution_results>\n{exec_clean[:2500]}\n</execution_results>\n"
            if exec_clean
            else ""
        )
        grade_text = self._format_grade_summary_for_discuss(grade_summary)
        grade_section = (
            f"\n<grader_assessment>\n{grade_text}\n</grader_assessment>\n"
            if grade_text
            else ""
        )
        rubric_clean = (custom_rubric or "").strip()
        grading_rubric_section = (
            f"\n<grading_rubric>\n{rubric_clean[:4000]}\n</grading_rubric>\n"
            if rubric_clean
            else ""
        )
        convo = "\n".join(
            f"{'Instructor' if role == 'assistant' else 'Student'}: {text}"
            for role, text in (history or [])[-12:]
        )

        if allow_memory_edit:
            mem = card_memory or {}
            aw_list = [str(x).strip() for x in (mem.get("active_weaknesses") or []) if str(x).strip()]
            aw_text = "\n".join(f"- {w}" for w in aw_list) if aw_list else "(none)"
            mnem_text = str(mem.get("mnemonic_vignette") or "").strip() or "(none)"
            doc_text = str(mem.get("documentation") or "").strip()[:3500] or "(none)"
            memory_section = (
                "\n<card_memory_permission>GRANTED_FOR_THIS_REQUEST</card_memory_permission>\n"
                "<current_card_memory>\n"
                f"active_weaknesses:\n{aw_text}\n\n"
                f"mnemonic_vignette:\n{mnem_text}\n\n"
                f"documentation:\n{doc_text}\n"
                "</current_card_memory>\n"
            )
            output_format_instruction = (
                "6. MEMORY EDIT PERMISSION IS GRANTED FOR THIS REQUEST. You MAY directly edit this card's stored memory "
                "using the JSON schema below if the student asks to add, update, clean up, or remove hints/mistakes/notes/recall cues. "
                "Only modify fields relevant to what the student requested; leave untouched fields empty/null.\n"
                "   - `add_active_weaknesses`: short, specific future-review mistake reminders (shown automatically on future reviews as 'Where you stumbled').\n"
                "   - `remove_active_weaknesses`: exact strings from `active_weaknesses` to remove.\n"
                "   - `replace_active_weaknesses`: optional full replacement list (null unless replacing the whole list).\n"
                "   - `set_mnemonic_vignette`: optional concise one-line recall cue (null to leave unchanged, empty string to clear).\n"
                "   - `append_documentation`: optional concise Markdown note/hint block to append to card documentation (null if none).\n"
                "   - `replace_documentation`: optional full replacement documentation (null unless rewriting/clearing it).\n"
                "Respond ONLY with valid JSON (no markdown fence wrapper):\n"
                '{"reply": "Clear Markdown explanation confirming what you saved or answering the question", '
                '"memory_updates": {"add_active_weaknesses": [], "remove_active_weaknesses": [], '
                '"replace_active_weaknesses": null, "set_mnemonic_vignette": null, '
                '"append_documentation": null, "replace_documentation": null}}'
            )
        else:
            memory_section = (
                "\n<card_memory_permission>NOT_GRANTED_FOR_THIS_REQUEST</card_memory_permission>\n"
            )
            output_format_instruction = (
                "6. Respond directly in clear, natural Markdown prose (no JSON wrapper, no Python dict, and no XML tags). "
                "If the student explicitly asks you to save or edit hints in this card's stored memory, still give them the ready-to-save hints "
                "and briefly note that they can toggle 'Allow memory edit' below and re-send to save them directly to this card."
            )

        card_lang = _detect_card_language(front, back)
        lang_directive = (
            "\n\nIMPORTANT: This flashcard is in Spanish (español). "
            "Write your entire response 100% in Spanish (español) — never in English."
            if card_lang == "es"
            else ""
        )
        discuss_prompt = (
            POST_GRADE_DISCUSS_PROMPT.format(
                front=front,
                back=back,
                reference_tests_section=reference_tests_section,
                user_answer=(user_answer or "").strip() or "(no solution submitted)",
                student_tests_section=student_tests_section,
                execution_section=execution_section,
                grade_section=grade_section,
                grading_rubric_section=grading_rubric_section,
                history=convo or "(none yet)",
                question=question.strip(),
                memory_section=memory_section,
                output_format_instruction=output_format_instruction,
            )
            + lang_directive
        )
        target_model = model or self.model
        with antigravity_feature_scope("answer_discussion"):
            raw = await self._generate(
                discuss_prompt,
                target_model,
                allow_smaller_model=allow_smaller_model,
            )
        reply = ""
        memory_updates: dict | None = None
        try:
            data = parse_json(raw)
            if isinstance(data, dict) and isinstance(data.get("reply"), str):
                reply = data["reply"].strip()
                if allow_memory_edit and isinstance(data.get("memory_updates"), dict):
                    memory_updates = data["memory_updates"]
        except GradingUnavailable:
            reply = ""

        if not reply:
            cleaned = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S).strip()
            fence = re.match(r"^```(?:json|markdown|md)?\s*\n(.*?)\n```$", cleaned, re.S)
            if fence:
                cleaned = fence.group(1).strip()
            reply = cleaned

        if not reply:
            raise GradingUnavailable("empty discussion reply")

        return {
            "reply": reply,
            "model_used": self.last_used_model or target_model,
            "memory_updates": memory_updates,
        }

    # ── leech remediation (§3.2) ────────────────────────────────────────────

    async def suggest_leech_remediation(
        self, front: str, back: str, lapses: int, failed_answers: list[str]
    ) -> dict:
        answers = "\n".join(f"- {a}" for a in failed_answers[:8]) or "- (none recorded)"
        target_model = self.model
        with antigravity_feature_scope("leech_remediation"):
            raw = await self._generate(
                LEECH_PROMPT.format(front=front, back=back, lapses=lapses, failed_answers=answers),
                target_model,
            )
        data = parse_json(raw)
        kind = data.get("kind") if isinstance(data, dict) else None
        if kind not in ("rewrite", "split", "ambiguous"):
            kind = "ambiguous"
        cards = data.get("cards") if isinstance(data, dict) else []
        return {
            "kind": kind,
            "rationale": str(data.get("rationale", "")).strip() if isinstance(data, dict) else "",
            "cards": [c for c in (cards or []) if isinstance(c, dict)],
        }

    async def decompose_card_atomicity(self, front: str, back: str) -> list[dict[str, str]]:
        """Decomposes a complex, non-atomic card into 2-4 atomic question-answer pairs."""
        prompt = (
            "You are a cognitive science and spaced repetition expert specializing in the "
            "Minimum Information Principle (Rule of Atomicity).\n"
            "The user has a flashcard that is too complex, lengthy, or tests multiple facts at once.\n"
            "Deconstruct it into 2 to 4 simple, concise, and atomic flashcards. Each card must test exactly "
            "ONE fact with a clear, concise question and a short, direct answer (under 15 words).\n\n"
            f"Original Card Prompt:\n{front}\n\n"
            f"Original Card Answer:\n{back}\n\n"
            "Output JSON with a 'cards' array of objects with 'front' and 'back' fields."
        )
        schema = {
            "type": "OBJECT",
            "properties": {
                "cards": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "front": {"type": "STRING"},
                            "back": {"type": "STRING"},
                        },
                        "required": ["front", "back"],
                    },
                }
            },
            "required": ["cards"],
        }
        with antigravity_feature_scope("card_decomposition"):
            raw = await self._generate(prompt, self.model, response_schema=schema)
        data = parse_json(raw)
        cards = data.get("cards") if isinstance(data, dict) else []
        out = []
        for c in cards:
            if isinstance(c, dict) and c.get("front") and c.get("back"):
                out.append({"front": str(c["front"]).strip(), "back": str(c["back"]).strip()})
        return out

    async def _verify_ollama(self) -> list[str]:
        """Confirm Ollama daemon is reachable and list downloaded models."""
        async with httpx.AsyncClient(
            timeout=5.0,
            trust_env=ollama_trust_env(self.base_url),
        ) as client:
            try:
                resp = await client.get(f"{self.base_url}/api/tags")
                resp.raise_for_status()
                data = resp.json()
                models = [
                    m.get("name", "")
                    for m in data.get("models", [])
                    if m.get("name") and is_allowed_qwen_coder_model(m.get("name"))
                ]
                return sorted(models)
            except Exception as exc:
                raise GradingUnavailable(
                    f"Could not connect to Ollama at {self.base_url} ({exc}). Is Ollama running?"
                ) from exc

    async def verify_engine(self) -> list[str]:
        """Confirm the active LLM engine (Antigravity CLI or local Ollama) is ready."""
        if is_antigravity_model(self.model):
            if not self.allow_antigravity:
                raise GradingUnavailable("Antigravity subscription is not authorized for this account.")
            models, _cli, err = await discover_antigravity_models()
            if err or not models:
                raise GradingUnavailable(err or "Antigravity CLI is not available.")
            return models
        return await self._verify_ollama()

    async def verify_all_engines(self) -> dict[str, Any]:
        """Concurrently inspect available LLM engines (Antigravity only when authorized)."""
        async def _check_ollama() -> tuple[list[str], str | None]:
            try:
                return await self._verify_ollama(), None
            except Exception as exc:
                return [], str(exc)

        if self.allow_antigravity:
            (ollama_models, ollama_err), (agy_models, agy_cli, agy_err) = await asyncio.gather(
                _check_ollama(),
                discover_antigravity_models(),
            )
            agy_payload = {
                "authorized": True,
                "connected": agy_err is None and len(agy_models) > 0,
                "installed": agy_cli is not None,
                "cli_path": agy_cli,
                "models": agy_models,
                "catalog": list(ANTIGRAVITY_CATALOG),
                "error": agy_err,
            }
        else:
            ollama_models, ollama_err = await _check_ollama()
            agy_payload = {
                "authorized": False,
                "connected": False,
                "installed": False,
                "cli_path": None,
                "models": [],
                "catalog": [],
                "error": None,
            }

        return {
            "ollama": {
                "connected": ollama_err is None,
                "base_url": self.base_url,
                "models": ollama_models,
                "error": ollama_err,
            },
            "antigravity": agy_payload,
        }


# ── parsing & sanity checks ─────────────────────────────────────────────────


def _normalize_generated_card(c: dict) -> dict:
    """One model-proposed card, coerced to the shape the accept endpoints take."""
    is_cloze = c.get("kind") == "cloze" and bool(c.get("cloze_text"))
    is_code = (
        c.get("kind") == "code"
        or bool(c.get("starter_code"))
        or bool(c.get("starter_tests"))
        or bool(c.get("reference_tests"))
        or bool(c.get("ref_tests"))
    )
    image = str(c.get("image") or c.get("image_url") or c.get("picture") or "").strip() or None
    raw_front = str(c.get("front", "")).strip()
    starter_code = c.get("starter_code")
    lang = c.get("language")
    raw_ref_tests = c.get("reference_tests") or c.get("ref_tests") or c.get("test_solution")
    clean_back, clean_ref_tests = split_solution_and_reference_tests(
        str(c.get("back", "")).strip(),
        str(raw_ref_tests).strip() if isinstance(raw_ref_tests, str) and raw_ref_tests.strip() else None,
        is_code=is_code,
    )
    socratic_lesson = str(c.get("socratic_lesson") or c.get("lesson") or "").strip() or None
    raw_kps = c.get("key_points")
    key_points = [str(p).strip() for p in raw_kps if str(p).strip()] if isinstance(raw_kps, list) else []
    raw_tiers = c.get("socratic_lessons")
    socratic_lessons: dict[str, dict] | None = None
    if isinstance(raw_tiers, dict):
        parsed_tiers: dict[str, dict] = {}
        for tier in ("easy", "medium", "hard"):
            tv = raw_tiers.get(tier)
            if isinstance(tv, str) and tv.strip():
                parsed_tiers[tier] = {"lesson": tv.strip(), "key_points": []}
            elif isinstance(tv, dict):
                t_body = str(tv.get("lesson") or tv.get("body") or "").strip()
                t_kps_raw = tv.get("key_points")
                t_kps = [str(p).strip() for p in t_kps_raw if str(p).strip()] if isinstance(t_kps_raw, list) else []
                if t_body:
                    parsed_tiers[tier] = {"lesson": t_body, "key_points": t_kps}
        if parsed_tiers:
            socratic_lessons = parsed_tiers
            med = parsed_tiers.get("medium") or parsed_tiers.get("easy") or parsed_tiers.get("hard")
            if med:
                if not socratic_lesson:
                    socratic_lesson = med["lesson"]
                if not key_points and med["key_points"]:
                    key_points = med["key_points"]
    item = {
        "kind": "cloze" if is_cloze else ("code" if (is_code or clean_ref_tests) else "qa"),
        "front": format_question_with_code_blocks(
            raw_front,
            starter_code=starter_code,
            language=lang,
        ),
        "back": clean_back,
        "cloze_text": str(c.get("cloze_text", "")).strip() or None,
        "socratic_lesson": socratic_lesson,
        "key_points": key_points,
        "socratic_lessons": socratic_lessons,
    }
    if image:
        item["image"] = image
    if is_code or clean_ref_tests:
        item["title"] = c.get("title")
        item["starter_code"] = (
            strip_exhaustive_assignment_comments(str(starter_code), strip_short_todo=False)
            if isinstance(starter_code, str) and starter_code.strip()
            else None
        )
        raw_starter_tests = c.get("starter_tests")
        item["starter_tests"] = (
            strip_exhaustive_assignment_comments(str(raw_starter_tests), strip_short_todo=False)
            if isinstance(raw_starter_tests, str) and raw_starter_tests.strip()
            else None
        )
        item["reference_tests"] = clean_ref_tests
        item["test_cases"] = c.get("test_cases") or []
        if lang:
            item["language"] = lang
    return item


def grade_for_score(score: float) -> str:
    """Bucket a 0-100 correctness score into the 4-point scale FSRS's
    scheduling math is defined over (§4.1). The score is what the user sees
    and what grading reasons about; FSRS still needs one of Again/Hard/Good/
    Easy, since stability/difficulty transitions are only defined per rating —
    that's py-fsrs's API, not a choice this app can route around.
    """
    for threshold, grade in SCORE_BANDS:
        if score >= threshold:
            return grade
    return "again"


def _normalize_result(data: dict) -> dict:
    if "score" not in data:
        raise GradingUnavailable("response missing score")
    score = parse_score(data["score"])
    try:
        confidence = float(data.get("confidence", 0.5))
    except (TypeError, ValueError):
        confidence = 0.5
    raw_sf = str(data.get("socratic_followup") or "").strip()
    if raw_sf.lower() in ("null", "none"):
        raw_sf = ""
    return {
        "score": score,
        "grade": grade_for_score(score),
        "confidence": min(max(confidence, 0.0), 1.0),
        "matched_points": [str(x).strip() for x in (data.get("matched_points") or []) if str(x).strip()][:12],
        "missed_points": [str(x).strip() for x in (data.get("missed_points") or []) if str(x).strip()][:12],
        "overlooked_phrases": [str(x).strip() for x in (data.get("overlooked_phrases") or []) if str(x).strip()][:12],
        "weaknesses": [str(x).strip() for x in (data.get("weaknesses") or []) if str(x).strip()][:12],
        "improvements": [str(x).strip() for x in (data.get("improvements") or []) if str(x).strip()][:12],
        "persistent_weaknesses": [str(x).strip() for x in (data.get("persistent_weaknesses") or []) if str(x).strip()][:12],
        "reasoning": str(data.get("reasoning", "")).strip(),
        "socratic_followup": raw_sf or None,
    }


def _normalize_dual_result(data: dict) -> dict:
    sol_raw = data.get("solution")
    tst_raw = data.get("tests")
    if not isinstance(sol_raw, dict) or not isinstance(tst_raw, dict):
        raise GradingUnavailable("dual grading response missing 'solution' or 'tests' object")
    sol_norm = _normalize_result(sol_raw)
    tst_norm = _normalize_result(tst_raw)
    return {
        "solution": sol_norm,
        "tests": tst_norm,
        "confidence": min(float(sol_norm["confidence"]), float(tst_norm["confidence"])),
    }


def _tokens(text: str) -> set[str]:
    cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", text)
    cleaned = re.sub(r"\{/?(?:red|green|blue|u|star|purple)\}|==", " ", cleaned)
    return {w for w in re.findall(r"[a-z0-9]+", cleaned.lower()) if w not in _STOPWORDS and len(w) > 2}


def heuristic_overlap(reference: str, answer: str) -> float:
    """Cheap keyword-overlap check that runs alongside the LLM call (§4.3):
    the fraction of the reference answer's content words the user reproduced."""
    ref, ans = _tokens(reference), _tokens(answer)
    if not ref:
        return 1.0 if ans else 0.0
    return len(ref & ans) / len(ref)


def leaks_reference_answer(back: str, message: str) -> bool:
    """Whether a Socratic Guide message gives the reference answer away.

    Two checks, because neither alone covers the range of answers:

    **Verbatim containment** is what catches short answers. ``_tokens`` drops
    anything under three characters, so a reference of "4" or "pH" reduces to
    an *empty* token set — and ``heuristic_overlap`` reports an empty
    reference as a perfect 1.0 match. That is the right call when grading a
    user's answer (nothing to miss means nothing was missed) and exactly
    backwards here, where it condemned every message on such a card. Matched
    on word boundaries so "4" doesn't fire on "40" and "pH" doesn't fire on
    "phase".

    **Token overlap** then catches the longer case the containment check
    can't: a multi-word answer restated in the model's own words.
    """
    ref = back.strip()
    if not ref:
        return False

    pattern = re.escape(ref)
    if ref[:1].isalnum():
        pattern = r"\b" + pattern
    if ref[-1:].isalnum():
        pattern = pattern + r"\b"
    if re.search(pattern, message, re.I):
        return True

    # No comparable tokens (a short or purely symbolic answer) means the
    # containment check above was the whole test — an empty-reference overlap
    # score would only ever produce a false positive.
    if not _tokens(ref):
        return False
    return heuristic_overlap(ref, message) > SOCRATIC_LEAK_THRESHOLD


def disagrees_with_heuristic(grade: str, overlap: float) -> bool:
    """True when heuristic and LLM diverge enough to ask the user (§4.3).

    Only the two unambiguous directions are flagged: the model called it right
    while the answer shares almost nothing with the reference, or it called it
    wrong while the answer reproduced nearly all of it.
    """
    if grade in ("good", "easy") and overlap < 0.15:
        return True
    return bool(grade == "again" and overlap > 0.8)


def apply_bias(score: int, bias: float) -> int:
    """Per-user calibration (§4.3): nudge the *score* by the running average of
    the user's own overrides instead of fine-tuning anything.

    This adjusts the score rather than the grade so the two can never
    contradict each other. Nudging the grade alone produced visible nonsense:
    a score of 85 shown next to a suggested "easy", while the Easy button in
    front of the user is labelled 90-100%.

    Bias is accumulated in grade steps (see confirm_review), so it is scaled
    into score points here. The step is wide enough that a full one-grade bias
    reliably carries a mid-band score into the neighbouring band, which is what
    a one-grade correction is asking for.
    """
    return round(min(max(score + bias * BIAS_SCORE_STEP, 0.0), 100.0))


_SPANISH_WORDS = {
    "qué", "que", "cuál", "cuáles", "cómo", "dónde", "cuándo", "quién", "quiénes",
    "el", "la", "los", "las", "un", "una", "unos", "unas", "del", "al",
    "de", "en", "por", "para", "con", "sin", "entre", "sobre", "desde", "hasta",
    "según", "mientras", "ambos", "ambas", "son", "eran", "fue", "fueron",
    "comparar", "diferencia", "semejanza", "siglo", "ensayo", "explica", "describe",
}

_ENGLISH_WORDS = {
    "the", "and", "both", "first", "second", "third", "finally", "while", "however",
    "whereas", "instead", "between", "with", "from", "this", "that", "these", "those",
    "which", "what", "when", "where", "how", "why", "must", "note", "features",
    "displays", "shows", "replaces", "covers", "answer", "question", "compare",
    "contrast", "although", "because", "therefore", "other", "another",
}


def _detect_card_language(front: str, back: str) -> str | None:
    """Detect whether a flashcard is written in Spanish ('es') so prompts can enforce output language."""
    combined = f"{front or ''}\n{back or ''}"
    lowered = combined.lower()
    words = re.findall(r"[a-záéíóúüñ]+", lowered)
    es_diacritics = len(re.findall(r"[áéíóúüñ¿¡]", lowered))
    es_hits = sum(1 for w in words if w in _SPANISH_WORDS)
    en_hits = sum(1 for w in words if w in _ENGLISH_WORDS)
    if (es_diacritics >= 2 or es_hits >= 3) and (es_hits + es_diacritics) > en_hits * 2:
        return "es"
    return None


def _looks_english(text: str) -> bool:
    """Return True when generated prose is clearly English rather than Spanish."""
    if not text or not text.strip():
        return False
    words = re.findall(r"[a-záéíóúüñ]+", text.lower())
    en_hits = sum(1 for w in words if w in _ENGLISH_WORDS)
    es_hits = sum(1 for w in words if w in _SPANISH_WORDS)
    return en_hits >= 4 and en_hits > es_hits * 3
