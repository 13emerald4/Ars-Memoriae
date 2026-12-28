"""Antigravity subscription quota (`agy usage --json`) & per-call token/quota ledger service."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
import uuid
import weakref
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import SessionLocal
from app.models import AntigravityUsageLog

log = logging.getLogger(__name__)

FEATURE_LABELS: dict[str, str] = {
    "grading": "Card Answer Grading",
    "socratic_guide": "Socratic Guide",
    "line_hint": "Code Line Hint",
    "weakness_hint": "Weakness Hint",
    "answer_discussion": "Answer Discussion",
    "lesson": "Card Lesson",
    "card_generation": "Card Generation",
    "leech_remediation": "Leech Remediation",
    "card_decomposition": "Card Decomposition",
    "socratic_tutor": "Socratic Tutor",
    "lexicon": "Lexicon Lookup",
    "code_lab": "Code Lab",
    "deck_docs": "Deck Docs Q&A",
    "neuroscience": "Neuroscience & Mnemonics",
    "assistant": "AI Assistant",
}

# (monotonic_ts, raw_stdout, cli_path, error_msg)
_AGY_QUOTA_CACHE: tuple[float, str, str | None, str | None] | None = None
_AGY_QUOTA_TTL_SEC = 45.0

# Per-pool latest observed account quota: pool -> (monotonic_ts, {"5h": ..., "weekly": ...})
_POOL_BASELINES: dict[str, tuple[float, dict[str, dict[str, Any]]]] = {}
_LOOP_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)
_PENDING_QUOTA_TASKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, set[asyncio.Task[Any]]
] = weakref.WeakKeyDictionary()


def _get_loop_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _LOOP_LOCKS.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _LOOP_LOCKS[loop] = lock
    return lock


def feature_display_label(feature: str | None) -> str:
    key = (feature or "assistant").strip().lower() or "assistant"
    if key in FEATURE_LABELS:
        return FEATURE_LABELS[key]
    return key.replace("_", " ").replace("-", " ").title()


def pool_for_model(model: str | None) -> str:
    """Return the Antigravity quota pool (`gemini` or `3p`) for `model`."""
    m = (model or "").strip().lower()
    if m.startswith("antigravity:"):
        m = m.split(":", 1)[1]
    if m.startswith(("claude", "gpt")):
        return "3p"
    return "gemini"


def _pool_for_group_name(group_name: str) -> str:
    g = (group_name or "").strip().lower()
    if any(tok in g for tok in ("claude", "gpt", "3p", "third")):
        return "3p"
    return "gemini"


def invalidate_antigravity_quota_cache() -> None:
    """Drop cached `agy usage` output so the next read reflects recent subscription consumption."""
    global _AGY_QUOTA_CACHE
    _AGY_QUOTA_CACHE = None


def reset_antigravity_quota_tracking_state() -> None:
    """Clear both cached `agy usage` output and baseline snapshots (used in tests)."""
    invalidate_antigravity_quota_cache()
    _POOL_BASELINES.clear()


def _safe_nonneg_int(val: Any) -> int:
    try:
        if val is None or isinstance(val, bool):
            return 0
        return max(0, int(val))
    except (TypeError, ValueError):
        return 0


def extract_agy_envelope_usage(
    envelope: dict[str, Any] | None,
    elapsed_ms: int = 0,
) -> dict[str, Any]:
    """Extract normalized token & timing fields from an `agy -p --output-format json` envelope."""
    usage_raw = envelope.get("usage") if isinstance(envelope, dict) else None
    usage = usage_raw if isinstance(usage_raw, dict) else {}

    input_tokens = _safe_nonneg_int(usage.get("input_tokens"))
    output_tokens = _safe_nonneg_int(usage.get("output_tokens"))
    thinking_tokens = _safe_nonneg_int(usage.get("thinking_tokens"))
    cache_read_tokens = _safe_nonneg_int(
        usage.get("cache_read_tokens")
        if usage.get("cache_read_tokens") is not None
        else usage.get("cached_tokens")
    )
    total_tokens = _safe_nonneg_int(usage.get("total_tokens"))
    computed_sum = input_tokens + output_tokens + thinking_tokens + cache_read_tokens
    if total_tokens <= 0 and computed_sum > 0:
        total_tokens = computed_sum

    duration_ms = max(0, int(elapsed_ms))
    if isinstance(envelope, dict) and envelope.get("duration_seconds") is not None:
        try:
            dur_sec = float(envelope["duration_seconds"])
            if dur_sec > 0:
                duration_ms = max(1, round(dur_sec * 1000.0))
        except (TypeError, ValueError):
            pass

    conv_id: str | None = None
    if isinstance(envelope, dict):
        raw_cid = str(envelope.get("conversation_id") or "").strip()
        if raw_cid:
            conv_id = raw_cid

    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "thinking_tokens": thinking_tokens,
        "cache_read_tokens": cache_read_tokens,
        "total_tokens": total_tokens,
        "duration_ms": duration_ms,
        "conversation_id": conv_id,
    }


def _extract_pools_from_parsed(parsed: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    """Extract `{pool: {window: {remaining_pct_exact, reset_at, window_started}}}` from parsed quota."""
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for grp in parsed.get("groups") or []:
        pool = _pool_for_group_name(str(grp.get("name") or ""))
        win_map: dict[str, dict[str, Any]] = {}
        for b in grp.get("buckets") or []:
            w = str(b.get("window") or "").lower()
            if w in ("5h", "weekly"):
                rem_exact = float(b.get("remaining_fraction", 0.0)) * 100.0
                win_map[w] = {
                    "remaining_pct_exact": round(rem_exact, 6),
                    "reset_at": b.get("reset_at"),
                    "window_started": bool(b.get("window_started")),
                }
        if win_map:
            out[pool] = win_map
    return out


def _update_pool_baselines_from_parsed(parsed: dict[str, Any], mono_ts: float) -> dict[str, dict[str, dict[str, Any]]]:
    pools = _extract_pools_from_parsed(parsed)
    for p, win_map in pools.items():
        _POOL_BASELINES[p] = (mono_ts, win_map)
    return pools


def _compute_bucket_delta(
    before_b: dict[str, Any] | None,
    after_b: dict[str, Any] | None,
) -> float | None:
    if not before_b or not after_b:
        return None
    after_rem = float(after_b.get("remaining_pct_exact", 0.0))
    before_rem = float(before_b.get("remaining_pct_exact", 0.0))
    if (
        before_b.get("window_started")
        and after_b.get("window_started")
        and before_b.get("reset_at") != after_b.get("reset_at")
    ):
        delta = max(0.0, 100.0 - after_rem)
    else:
        delta = max(0.0, before_rem - after_rem)
    return round(delta, 4)


async def capture_pre_call_quota_snapshot(
    model: str,
    *,
    max_age_sec: float = 45.0,
) -> dict[str, Any] | None:
    """Return a recent pre-call quota snapshot for `model`'s pool, refreshing if stale."""
    pool = pool_for_model(model)
    mono_now = time.monotonic()

    existing = _POOL_BASELINES.get(pool)
    if existing is not None:
        ts, win_map = existing
        if (mono_now - ts) < max_age_sec and win_map:
            return {
                "captured_at": ts,
                "pool": pool,
                "windows": {k: dict(v) for k, v in win_map.items()},
            }

    if _AGY_QUOTA_CACHE is not None:
        cached_at, cached_stdout, _cli, cached_err = _AGY_QUOTA_CACHE
        if cached_stdout and cached_err is None and (mono_now - cached_at) < max_age_sec:
            parsed = parse_agy_usage_output(cached_stdout, active_model=model)
            pools = _update_pool_baselines_from_parsed(parsed, cached_at)
            if pool in pools:
                return {
                    "captured_at": cached_at,
                    "pool": pool,
                    "windows": {k: dict(v) for k, v in pools[pool].items()},
                }

    res = await fetch_antigravity_subscription_quota(
        active_model=model,
        force_refresh=True,
        timeout_sec=5.0,
        update_baseline=True,
    )
    if res.get("available"):
        entry = _POOL_BASELINES.get(pool)
        if entry is not None:
            ts, win_map = entry
            return {
                "captured_at": ts,
                "pool": pool,
                "windows": {k: dict(v) for k, v in win_map.items()},
            }
    return None


async def _measure_and_update_quota_delta(
    *,
    row_id: uuid.UUID,
    model: str,
    pre_snapshot: dict[str, Any] | None,
) -> None:
    """Measure post-call `agy usage --json` and persist the observed quota % delta on `row_id`."""
    pool = pool_for_model(model)
    try:
        async with _get_loop_lock():
            # Read the baseline BEFORE fetching after_res so we never compare after_res to itself.
            before_windows: dict[str, dict[str, Any]] | None = None
            pre_ts = float(pre_snapshot.get("captured_at") or 0.0) if pre_snapshot else 0.0
            base_entry = _POOL_BASELINES.get(pool)
            if base_entry is not None and base_entry[0] >= pre_ts:
                before_windows = base_entry[1]
            elif pre_snapshot and isinstance(pre_snapshot.get("windows"), dict):
                before_windows = pre_snapshot["windows"]

            after_res = await fetch_antigravity_subscription_quota(
                active_model=model,
                force_refresh=True,
                timeout_sec=6.0,
                update_baseline=False,
            )
            if not after_res.get("available"):
                return

            after_pools = _extract_pools_from_parsed(after_res)
            after_pool = after_pools.get(pool)
            if not after_pool:
                return

            _update_pool_baselines_from_parsed(after_res, time.monotonic())

            if not before_windows:
                return

            delta_5h = _compute_bucket_delta(before_windows.get("5h"), after_pool.get("5h"))
            delta_weekly = _compute_bucket_delta(
                before_windows.get("weekly"), after_pool.get("weekly")
            )
            reset_5h = (after_pool.get("5h") or {}).get("reset_at")
            reset_weekly = (after_pool.get("weekly") or {}).get("reset_at")

            async with SessionLocal() as db:
                await db.execute(
                    update(AntigravityUsageLog)
                    .where(AntigravityUsageLog.id == row_id)
                    .values(
                        quota_pool=pool,
                        quota_5h_delta_pct=delta_5h,
                        quota_weekly_delta_pct=delta_weekly,
                        quota_5h_reset_at=reset_5h,
                        quota_weekly_reset_at=reset_weekly,
                    )
                )
                await db.commit()
    except Exception as exc:
        log.debug("Skipping post-call Antigravity quota delta update: %s", exc)


async def flush_pending_quota_probes(timeout_sec: float = 6.0) -> None:
    """Wait briefly for any in-flight post-call quota probe tasks before reading telemetry."""
    loop = asyncio.get_running_loop()
    loop_tasks = _PENDING_QUOTA_TASKS.get(loop)
    pending = [t for t in list(loop_tasks or ()) if not t.done()]
    if not pending:
        return
    with contextlib.suppress(Exception):
        await asyncio.wait_for(
            asyncio.gather(*pending, return_exceptions=True),
            timeout=timeout_sec,
        )


async def record_antigravity_usage(
    *,
    user_id: uuid.UUID | None,
    model: str,
    feature: str | None = None,
    envelope: dict[str, Any] | None = None,
    elapsed_ms: int = 0,
    status: str = "ok",
    pre_quota_snapshot: dict[str, Any] | None = None,
    measure_quota_delta: bool = False,
) -> dict[str, Any]:
    """Persist one `agy` invocation's token telemetry and optionally measure quota delta."""
    invalidate_antigravity_quota_cache()
    parsed = extract_agy_envelope_usage(envelope, elapsed_ms=elapsed_ms)
    clean_feature = (feature or "assistant").strip().lower() or "assistant"
    clean_model = (model or "").strip().lower() or "antigravity:unknown"
    clean_status = "error" if status == "error" else "ok"
    pool = pool_for_model(clean_model)

    row_id: uuid.UUID | None = None
    try:
        async with SessionLocal() as db:
            row = AntigravityUsageLog(
                user_id=user_id,
                model=clean_model,
                feature=clean_feature,
                input_tokens=parsed["input_tokens"],
                output_tokens=parsed["output_tokens"],
                thinking_tokens=parsed["thinking_tokens"],
                cache_read_tokens=parsed["cache_read_tokens"],
                total_tokens=parsed["total_tokens"],
                duration_ms=parsed["duration_ms"],
                conversation_id=parsed["conversation_id"],
                status=clean_status,
                quota_pool=pool,
            )
            db.add(row)
            await db.commit()
            row_id = row.id
    except Exception as exc:
        # Telemetry must never fail a user-facing grading or tutoring request.
        log.debug("Skipping Antigravity usage persistence: %s", exc)

    if measure_quota_delta and row_id is not None and user_id is not None:
        try:
            loop = asyncio.get_running_loop()
            loop_tasks = _PENDING_QUOTA_TASKS.setdefault(loop, set())
            task = asyncio.create_task(
                _measure_and_update_quota_delta(
                    row_id=row_id,
                    model=clean_model,
                    pre_snapshot=pre_quota_snapshot,
                )
            )
            loop_tasks.add(task)
            task.add_done_callback(loop_tasks.discard)
        except RuntimeError:
            pass

    return {
        **parsed,
        "model": clean_model,
        "feature": clean_feature,
        "status": clean_status,
        "quota_pool": pool,
    }


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return slug or "group"


def _group_matches_model(group_name: str, active_model: str | None) -> bool:
    if not active_model:
        return False
    m = active_model.strip().lower()
    if not m.startswith("antigravity:"):
        return False
    slug = m.split(":", 1)[1]
    g = group_name.strip().lower()
    if slug.startswith("gemini"):
        return "gemini" in g
    if slug.startswith(("claude", "gpt")):
        return any(tok in g for tok in ("claude", "gpt", "3p", "third"))
    return False


def _format_reset_countdown(
    reset_raw: str | None, remaining_fraction: float, now: datetime
) -> tuple[str | None, bool, str]:
    """Normalize `reset_time` ISO string into `(reset_at_iso, window_started, human_reset_in)`."""
    if not reset_raw:
        return None, False, "—"
    cleaned = reset_raw.strip()
    if not cleaned or cleaned.startswith("1970-01-01"):
        if remaining_fraction >= 0.999:
            return None, False, "Starts on first request"
        return None, False, "—"

    try:
        iso_norm = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
        dt = datetime.fromisoformat(iso_norm)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        dt_utc = dt.astimezone(UTC)
    except ValueError:
        return None, False, "—"

    if dt_utc.year < 2000:
        return None, False, "Starts on first request" if remaining_fraction >= 0.999 else "—"

    delta_sec = int((dt_utc - now).total_seconds())
    if delta_sec <= 0:
        return dt_utc.isoformat(), True, "Refreshing soon"

    days, rem = divmod(delta_sec, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = max(1, rem // 60) if days == 0 and hours == 0 else rem // 60

    if days > 0:
        label = f"{days}d {hours}h" if hours > 0 else f"{days}d"
    elif hours > 0:
        label = f"{hours}h {minutes}m" if minutes > 0 else f"{hours}h"
    else:
        label = f"{minutes}m"
    return dt_utc.isoformat(), True, label


def _normalize_bucket(raw: dict[str, Any], now: datetime) -> dict[str, Any]:
    name = str(raw.get("name") or "Quota Limit").strip()
    window_raw = str(raw.get("window") or "").strip().lower()
    if not window_raw:
        if "week" in name.lower():
            window_raw = "weekly"
        elif "hour" in name.lower() or "5h" in name.lower():
            window_raw = "5h"
        else:
            window_raw = "quota"

    try:
        rem_frac = float(raw.get("remaining_fraction", 0.0))
    except (TypeError, ValueError):
        rem_frac = 0.0
    rem_frac = max(0.0, min(1.0, rem_frac))
    used_frac = max(0.0, min(1.0, 1.0 - rem_frac))

    reset_at, window_started, reset_in = _format_reset_countdown(
        str(raw.get("reset_time") or "") or None,
        rem_frac,
        now,
    )

    return {
        "id": str(raw.get("id") or _slugify(f"{name}-{window_raw}")),
        "name": name,
        "window": window_raw,
        "description": str(raw.get("description") or "").strip() or None,
        "remaining_fraction": round(rem_frac, 6),
        "used_fraction": round(used_frac, 6),
        "remaining_pct": round(rem_frac * 100.0, 1),
        "used_pct": round(used_frac * 100.0, 1),
        "reset_at": reset_at,
        "window_started": window_started,
        "reset_in": reset_in,
    }


def _parse_tsv_groups(tsv_text: str, active_model: str | None, now: datetime) -> list[dict[str, Any]]:
    """Fallback parser for tab-separated `agy usage` output lines."""
    grouped: dict[str, list[dict[str, Any]]] = {}
    order: list[str] = []
    for raw_line in tsv_text.splitlines():
        line = raw_line.strip()
        if not line or "\t" not in line:
            continue
        parts = [p.strip() for p in line.split("\t")]
        if len(parts) < 3:
            continue
        group_name, bucket_name, pct_str = parts[0], parts[1], parts[2]
        reset_str = parts[3] if len(parts) >= 4 else ""
        pct_clean = pct_str.rstrip("%").strip()
        try:
            rem_frac = float(pct_clean) / 100.0
        except ValueError:
            continue
        if group_name not in grouped:
            grouped[group_name] = []
            order.append(group_name)
        grouped[group_name].append(
            _normalize_bucket(
                {
                    "id": _slugify(f"{group_name}-{bucket_name}"),
                    "name": bucket_name,
                    "remaining_fraction": rem_frac,
                    "reset_time": reset_str,
                },
                now,
            )
        )

    return [
        {
            "id": _slugify(gname),
            "name": gname,
            "pool": _pool_for_group_name(gname),
            "description": None,
            "matches_active_model": _group_matches_model(gname, active_model),
            "buckets": grouped[gname],
        }
        for gname in order
    ]


def parse_agy_usage_output(
    raw_stdout: str,
    *,
    active_model: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Parse `agy usage --json` (or plain TSV fallback) into structured quota groups."""
    ref_now = now or datetime.now(UTC)
    stdout = (raw_stdout or "").strip()
    envelope: dict[str, Any] | None = None

    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{"):
            continue
        try:
            candidate = json.loads(stripped)
            if isinstance(candidate, dict):
                envelope = candidate
                break
        except json.JSONDecodeError:
            continue

    if envelope is None and stdout.startswith("{"):
        try:
            candidate = json.loads(stdout)
            if isinstance(candidate, dict):
                envelope = candidate
        except json.JSONDecodeError:
            envelope = None

    description: str | None = None
    groups_out: list[dict[str, Any]] = []

    if isinstance(envelope, dict):
        cmd_obj = envelope.get("command")
        data_obj = cmd_obj.get("data") if isinstance(cmd_obj, dict) else None
        if isinstance(data_obj, dict):
            raw_desc = str(data_obj.get("description") or "").strip()
            if raw_desc:
                description = raw_desc
            raw_groups = data_obj.get("groups")
            if isinstance(raw_groups, list):
                for g in raw_groups:
                    if not isinstance(g, dict):
                        continue
                    gname = str(g.get("name") or "Models").strip()
                    gdesc = str(g.get("description") or "").strip() or None
                    raw_buckets = g.get("buckets")
                    buckets = [
                        _normalize_bucket(b, ref_now)
                        for b in (raw_buckets if isinstance(raw_buckets, list) else [])
                        if isinstance(b, dict)
                    ]
                    groups_out.append(
                        {
                            "id": _slugify(gname),
                            "name": gname,
                            "pool": _pool_for_group_name(gname),
                            "description": gdesc,
                            "matches_active_model": _group_matches_model(gname, active_model),
                            "buckets": buckets,
                        }
                    )

        if not groups_out and isinstance(envelope.get("response"), str):
            groups_out = _parse_tsv_groups(envelope["response"], active_model, ref_now)

    if not groups_out and stdout:
        groups_out = _parse_tsv_groups(stdout, active_model, ref_now)

    return {
        "description": description,
        "groups": groups_out,
    }


async def fetch_antigravity_subscription_quota(
    *,
    active_model: str | None = None,
    force_refresh: bool = False,
    timeout_sec: float = 15.0,
    update_baseline: bool = False,
) -> dict[str, Any]:
    """Query live Antigravity subscription limits via `agy usage --json`."""
    from app.services.grading_service import (
        _antigravity_sandbox_dir,
        _run_cli_subprocess,
        resolve_antigravity_executable,
    )

    global _AGY_QUOTA_CACHE
    mono_now = time.monotonic()
    wall_now = datetime.now(UTC)

    if not force_refresh and _AGY_QUOTA_CACHE is not None:
        cached_at, cached_stdout, cached_cli, cached_err = _AGY_QUOTA_CACHE
        if cached_stdout and cached_err is None and (mono_now - cached_at) < _AGY_QUOTA_TTL_SEC:
            parsed = parse_agy_usage_output(cached_stdout, active_model=active_model, now=wall_now)
            if update_baseline:
                _update_pool_baselines_from_parsed(parsed, cached_at)
            return {
                "available": len(parsed["groups"]) > 0,
                "cli_path": cached_cli,
                "cached": True,
                "error": None if parsed["groups"] else "No quota buckets returned by `agy usage`.",
                **parsed,
            }

    cli_path = resolve_antigravity_executable()
    if not cli_path:
        return {
            "available": False,
            "cli_path": None,
            "cached": False,
            "description": None,
            "groups": [],
            "error": "Antigravity CLI ('agy') was not found on PATH or in AppData\\Local\\agy\\bin\\agy.exe.",
        }

    try:
        returncode, stdout_b, stderr_b = await _run_cli_subprocess(
            [cli_path, "usage", "--json"],
            cwd=str(_antigravity_sandbox_dir()),
            timeout=timeout_sec,
        )
        stdout = stdout_b.decode("utf-8", errors="replace").strip()
        stderr = stderr_b.decode("utf-8", errors="replace").strip()
        if returncode != 0:
            err_msg = stderr or stdout or f"agy usage exited with code {returncode}"
            return {
                "available": False,
                "cli_path": cli_path,
                "cached": False,
                "description": None,
                "groups": [],
                "error": err_msg,
            }

        parsed = parse_agy_usage_output(stdout, active_model=active_model, now=wall_now)
        if not parsed["groups"]:
            return {
                "available": False,
                "cli_path": cli_path,
                "cached": False,
                "description": parsed["description"],
                "groups": [],
                "error": stderr or "No quota groups were returned by `agy usage --json`.",
            }

        _AGY_QUOTA_CACHE = (mono_now, stdout, cli_path, None)
        if update_baseline:
            _update_pool_baselines_from_parsed(parsed, mono_now)
        return {
            "available": True,
            "cli_path": cli_path,
            "cached": False,
            "error": None,
            **parsed,
        }
    except TimeoutError:
        return {
            "available": False,
            "cli_path": cli_path,
            "cached": False,
            "description": None,
            "groups": [],
            "error": "Timed out querying `agy usage`. Run `agy` in a terminal once to confirm your sign-in.",
        }
    except Exception as exc:
        return {
            "available": False,
            "cli_path": cli_path,
            "cached": False,
            "description": None,
            "groups": [],
            "error": f"Failed to query `agy usage`: {exc}",
        }


async def enrich_subscription_with_in_app_usage(
    db: AsyncSession,
    user_id: uuid.UUID,
    subscription: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Attach Ars Memoriae's observed `in_app_used_pct`, `in_app_calls`, and `in_app_tokens`
    to each active 5h / weekly quota bucket."""
    groups = subscription.get("groups") or []
    if not groups:
        return subscription

    ref_now = now or datetime.now(UTC)

    pending_buckets: list[tuple[dict[str, Any], Any, Any, Any]] = []
    for grp in groups:
        pool = str(grp.get("pool") or _pool_for_group_name(str(grp.get("name") or "")))
        for bucket in grp.get("buckets") or []:
            window = str(bucket.get("window") or "").lower()
            reset_at = bucket.get("reset_at")
            window_started = bool(bucket.get("window_started"))

            if window not in ("5h", "weekly"):
                continue

            if not window_started or not reset_at:
                bucket["in_app_used_pct"] = 0.0
                bucket["in_app_calls"] = 0
                bucket["in_app_measured_calls"] = 0
                bucket["in_app_tokens"] = 0
                continue

            delta_col = (
                AntigravityUsageLog.quota_5h_delta_pct
                if window == "5h"
                else AntigravityUsageLog.quota_weekly_delta_pct
            )
            reset_col = (
                AntigravityUsageLog.quota_5h_reset_at
                if window == "5h"
                else AntigravityUsageLog.quota_weekly_reset_at
            )
            span = timedelta(hours=5) if window == "5h" else timedelta(days=7)

            try:
                reset_dt = datetime.fromisoformat(str(reset_at))
                if reset_dt.tzinfo is None:
                    reset_dt = reset_dt.replace(tzinfo=UTC)
                window_start = reset_dt.astimezone(UTC) - span
            except ValueError:
                window_start = ref_now - span

            # Attribute legacy NULL-pool rows exclusively to the primary gemini pool
            # so they are never double-counted across both gemini and 3p buckets.
            pool_cond = (
                or_(
                    AntigravityUsageLog.quota_pool == pool,
                    AntigravityUsageLog.quota_pool.is_(None),
                )
                if pool == "gemini"
                else (AntigravityUsageLog.quota_pool == pool)
            )
            reset_cond = or_(
                reset_col == str(reset_at),
                (reset_col.is_(None) & (AntigravityUsageLog.created_at >= window_start)),
            )
            pending_buckets.append((bucket, delta_col, pool_cond, reset_cond))

    if pending_buckets:
        columns: list[Any] = []
        row_filters: list[Any] = []
        for _bucket_item, delta_col, pool_cond, reset_cond in pending_buckets:
            match = pool_cond & reset_cond
            row_filters.append(match)
            columns.extend(
                [
                    func.coalesce(func.sum(case((match, 1), else_=0)), 0),
                    func.coalesce(
                        func.sum(case((match & delta_col.is_not(None), 1), else_=0)), 0
                    ),
                    func.coalesce(func.sum(case((match, delta_col), else_=0.0)), 0.0),
                    func.coalesce(
                        func.sum(case((match, AntigravityUsageLog.total_tokens), else_=0)),
                        0,
                    ),
                ]
            )
        stmt = select(*columns).where(
            AntigravityUsageLog.user_id == user_id,
            or_(*row_filters),
        )
        agg_row = (await db.execute(stmt)).one_or_none()
        for idx, (bucket, _delta_col, _pool_cond, _reset_cond) in enumerate(pending_buckets):
            base = idx * 4
            calls = int(agg_row[base] or 0) if agg_row else 0
            measured = int(agg_row[base + 1] or 0) if agg_row else 0
            raw_sum = float(agg_row[base + 2] or 0.0) if agg_row else 0.0
            tok_sum = int(agg_row[base + 3] or 0) if agg_row else 0

            # Never display in-app % higher than total account used %
            acct_used = float(bucket.get("used_fraction", 0.0)) * 100.0
            capped_sum = min(raw_sum, acct_used) if acct_used > 0 else raw_sum

            bucket["in_app_used_pct"] = round(capped_sum, 3) if measured > 0 else None
            bucket["in_app_calls"] = calls
            bucket["in_app_measured_calls"] = measured
            bucket["in_app_tokens"] = tok_sum

    return subscription


def _empty_window_summary() -> dict[str, Any]:
    return {
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "thinking_tokens": 0,
        "cache_read_tokens": 0,
        "total_tokens": 0,
        "avg_duration_ms": 0,
        "quota_5h_delta_pct": 0.0,
        "quota_weekly_delta_pct": 0.0,
        "quota_measured_calls": 0,
    }


async def summarize_antigravity_token_usage(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    days: int = 14,
    recent_limit: int = 20,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Aggregate Ars Memoriae's local `agy` token & quota-delta ledger across windows, models, and features."""
    ref_now = now or datetime.now(UTC)
    cut_5h = ref_now - timedelta(hours=5)
    cut_24h = ref_now - timedelta(hours=24)
    cut_7d = ref_now - timedelta(days=7)
    series_days = max(1, min(60, int(days)))
    start_day_utc = (ref_now - timedelta(days=series_days - 1)).astimezone(UTC).date()
    cut_series = datetime.combine(start_day_utc, datetime.min.time(), tzinfo=UTC)

    user_filter = AntigravityUsageLog.user_id == user_id
    has_delta_cond = (
        AntigravityUsageLog.quota_5h_delta_pct.is_not(None)
        | AntigravityUsageLog.quota_weekly_delta_pct.is_not(None)
    )

    def _window_cols(cutoff: datetime | None) -> list[Any]:
        if cutoff is None:
            return [
                func.count(AntigravityUsageLog.id),
                func.coalesce(func.sum(AntigravityUsageLog.input_tokens), 0),
                func.coalesce(func.sum(AntigravityUsageLog.output_tokens), 0),
                func.coalesce(func.sum(AntigravityUsageLog.thinking_tokens), 0),
                func.coalesce(func.sum(AntigravityUsageLog.cache_read_tokens), 0),
                func.coalesce(func.sum(AntigravityUsageLog.total_tokens), 0),
                func.coalesce(func.sum(AntigravityUsageLog.duration_ms), 0),
                func.coalesce(func.sum(AntigravityUsageLog.quota_5h_delta_pct), 0.0),
                func.coalesce(func.sum(AntigravityUsageLog.quota_weekly_delta_pct), 0.0),
                func.coalesce(func.sum(case((has_delta_cond, 1), else_=0)), 0),
            ]
        cond = AntigravityUsageLog.created_at >= cutoff
        return [
            func.coalesce(func.sum(case((cond, 1), else_=0)), 0),
            func.coalesce(func.sum(case((cond, AntigravityUsageLog.input_tokens), else_=0)), 0),
            func.coalesce(func.sum(case((cond, AntigravityUsageLog.output_tokens), else_=0)), 0),
            func.coalesce(func.sum(case((cond, AntigravityUsageLog.thinking_tokens), else_=0)), 0),
            func.coalesce(func.sum(case((cond, AntigravityUsageLog.cache_read_tokens), else_=0)), 0),
            func.coalesce(func.sum(case((cond, AntigravityUsageLog.total_tokens), else_=0)), 0),
            func.coalesce(func.sum(case((cond, AntigravityUsageLog.duration_ms), else_=0)), 0),
            func.coalesce(
                func.sum(case((cond, AntigravityUsageLog.quota_5h_delta_pct), else_=0.0)), 0.0
            ),
            func.coalesce(
                func.sum(case((cond, AntigravityUsageLog.quota_weekly_delta_pct), else_=0.0)), 0.0
            ),
            func.coalesce(func.sum(case((cond & has_delta_cond, 1), else_=0)), 0),
        ]

    win_stmt = select(
        *_window_cols(cut_5h),
        *_window_cols(cut_24h),
        *_window_cols(cut_7d),
        *_window_cols(None),
    ).where(user_filter)

    win_row = (await db.execute(win_stmt)).one_or_none()

    def _unpack_window(row: Any, offset: int) -> dict[str, Any]:
        if row is None:
            return _empty_window_summary()
        calls = int(row[offset] or 0)
        dur_sum = int(row[offset + 6] or 0)
        return {
            "calls": calls,
            "input_tokens": int(row[offset + 1] or 0),
            "output_tokens": int(row[offset + 2] or 0),
            "thinking_tokens": int(row[offset + 3] or 0),
            "cache_read_tokens": int(row[offset + 4] or 0),
            "total_tokens": int(row[offset + 5] or 0),
            "avg_duration_ms": round(dur_sum / calls) if calls > 0 else 0,
            "quota_5h_delta_pct": round(float(row[offset + 7] or 0.0), 3),
            "quota_weekly_delta_pct": round(float(row[offset + 8] or 0.0), 3),
            "quota_measured_calls": int(row[offset + 9] or 0),
        }

    windows = {
        "last_5h": _unpack_window(win_row, 0),
        "last_24h": _unpack_window(win_row, 10),
        "last_7d": _unpack_window(win_row, 20),
        "all_time": _unpack_window(win_row, 30),
    }

    # Breakdown by model
    model_stmt = (
        select(
            AntigravityUsageLog.model,
            func.count(AntigravityUsageLog.id),
            func.coalesce(func.sum(AntigravityUsageLog.input_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.output_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.thinking_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.cache_read_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.total_tokens), 0),
            func.coalesce(func.avg(AntigravityUsageLog.duration_ms), 0),
            func.max(AntigravityUsageLog.created_at),
            func.coalesce(func.sum(AntigravityUsageLog.quota_5h_delta_pct), 0.0),
            func.coalesce(func.sum(AntigravityUsageLog.quota_weekly_delta_pct), 0.0),
        )
        .where(user_filter)
        .group_by(AntigravityUsageLog.model)
        .order_by(
            func.sum(AntigravityUsageLog.total_tokens).desc(),
            func.count(AntigravityUsageLog.id).desc(),
        )
    )
    by_model: list[dict[str, Any]] = []
    for r in (await db.execute(model_stmt)).all():
        last_dt = r[8]
        if isinstance(last_dt, datetime):
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=UTC)
            last_iso: str | None = last_dt.astimezone(UTC).isoformat()
        else:
            last_iso = str(last_dt) if last_dt else None
        by_model.append(
            {
                "model": str(r[0]),
                "calls": int(r[1] or 0),
                "input_tokens": int(r[2] or 0),
                "output_tokens": int(r[3] or 0),
                "thinking_tokens": int(r[4] or 0),
                "cache_read_tokens": int(r[5] or 0),
                "total_tokens": int(r[6] or 0),
                "avg_duration_ms": round(float(r[7] or 0)),
                "last_used_at": last_iso,
                "quota_5h_delta_pct": round(float(r[9] or 0.0), 3),
                "quota_weekly_delta_pct": round(float(r[10] or 0.0), 3),
            }
        )

    # Breakdown by feature
    feat_stmt = (
        select(
            AntigravityUsageLog.feature,
            func.count(AntigravityUsageLog.id),
            func.coalesce(func.sum(AntigravityUsageLog.input_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.output_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.thinking_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.cache_read_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.total_tokens), 0),
            func.coalesce(func.sum(AntigravityUsageLog.quota_5h_delta_pct), 0.0),
            func.coalesce(func.sum(AntigravityUsageLog.quota_weekly_delta_pct), 0.0),
        )
        .where(user_filter)
        .group_by(AntigravityUsageLog.feature)
        .order_by(
            func.sum(AntigravityUsageLog.total_tokens).desc(),
            func.count(AntigravityUsageLog.id).desc(),
        )
    )
    by_feature = [
        {
            "feature": str(r[0]),
            "label": feature_display_label(str(r[0])),
            "calls": int(r[1] or 0),
            "input_tokens": int(r[2] or 0),
            "output_tokens": int(r[3] or 0),
            "thinking_tokens": int(r[4] or 0),
            "cache_read_tokens": int(r[5] or 0),
            "total_tokens": int(r[6] or 0),
            "quota_5h_delta_pct": round(float(r[7] or 0.0), 3),
            "quota_weekly_delta_pct": round(float(r[8] or 0.0), 3),
        }
        for r in (await db.execute(feat_stmt)).all()
    ]

    # Daily series (portable across SQLite & Postgres)
    daily_buckets: dict[str, dict[str, int]] = {}
    for offset in range(series_days):
        day_key = (start_day_utc + timedelta(days=offset)).isoformat()
        daily_buckets[day_key] = {"calls": 0, "total_tokens": 0}

    series_stmt = select(
        AntigravityUsageLog.created_at,
        AntigravityUsageLog.total_tokens,
    ).where(user_filter, AntigravityUsageLog.created_at >= cut_series)
    for created_at, tot_tok in (await db.execute(series_stmt)).all():
        if isinstance(created_at, datetime):
            dt_utc = (
                created_at.replace(tzinfo=UTC)
                if created_at.tzinfo is None
                else created_at.astimezone(UTC)
            )
            dkey = dt_utc.date().isoformat()
        else:
            dkey = str(created_at)[:10]
        if dkey in daily_buckets:
            daily_buckets[dkey]["calls"] += 1
            daily_buckets[dkey]["total_tokens"] += int(tot_tok or 0)

    daily_series = [
        {"date": dkey, "calls": vals["calls"], "total_tokens": vals["total_tokens"]}
        for dkey, vals in daily_buckets.items()
    ]

    # Recent invocations
    recent_stmt = (
        select(AntigravityUsageLog)
        .where(user_filter)
        .order_by(AntigravityUsageLog.created_at.desc())
        .limit(max(1, min(100, int(recent_limit))))
    )
    recent_rows = (await db.execute(recent_stmt)).scalars().all()
    recent_calls = []
    for item in recent_rows:
        dt = item.created_at
        if isinstance(dt, datetime):
            dt_iso = (
                dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
            ).isoformat()
        else:
            dt_iso = str(dt)
        recent_calls.append(
            {
                "id": str(item.id),
                "created_at": dt_iso,
                "model": item.model,
                "feature": item.feature,
                "label": feature_display_label(item.feature),
                "input_tokens": item.input_tokens,
                "output_tokens": item.output_tokens,
                "thinking_tokens": item.thinking_tokens,
                "cache_read_tokens": item.cache_read_tokens,
                "total_tokens": item.total_tokens,
                "duration_ms": item.duration_ms,
                "status": item.status,
                "conversation_id": item.conversation_id,
                "quota_pool": item.quota_pool,
                "quota_5h_delta_pct": item.quota_5h_delta_pct,
                "quota_weekly_delta_pct": item.quota_weekly_delta_pct,
            }
        )

    return {
        "windows": windows,
        "by_model": by_model,
        "by_feature": by_feature,
        "daily_series": daily_series,
        "recent_calls": recent_calls,
    }


async def clear_antigravity_usage_logs(db: AsyncSession, user_id: uuid.UUID) -> int:
    """Delete local Ars Memoriae `agy` token usage logs for `user_id`."""
    res = await db.execute(
        delete(AntigravityUsageLog).where(AntigravityUsageLog.user_id == user_id)
    )
    await db.commit()
    return int(res.rowcount or 0)
