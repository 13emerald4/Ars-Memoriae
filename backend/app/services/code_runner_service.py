"""Code execution worker runner and test harness.

Runs user code against test cases in a child process, capturing stdout and
runtime and checking expected output, with timeout, output and memory guards.

This is NOT a sandbox (see `_run_worker`): the child runs as the backend's OS
user. Who may reach it is decided in `app.routers.deps.code_runner_user`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import weakref
from pathlib import Path
from typing import Any

# Just enough environment to start an interpreter. User code runs with the
# backend's OS privileges, so it must not also inherit the backend's secrets
# (SECRET_KEY, DATABASE_URL, ...) for free.
_WORKER_ENV_KEYS = frozenset({
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL",
})

_PYTHON_WORKER = Path(__file__).with_name("code_sandbox_worker.py")
_NODE_WORKER = Path(__file__).with_name("ts_sandbox_worker.mjs")

# Bounds on what one run can consume. Still NOT a sandbox (see _run_worker);
# these stop a runaway program from taking the whole machine with it.
MAX_CONCURRENT_RUNS = 2
MAX_OUTPUT_BYTES = 2 * 1024 * 1024
PYTHON_MEMORY_LIMIT_BYTES = 512 * 1024 * 1024
# Loading the TypeScript compiler and checking one answer takes well under a
# second on a desktop; this leaves room for a slow first load.
TYPE_CHECK_EXTRA_SECONDS = 6.0

# One semaphore per event loop: a loop-bound primitive created at import time
# breaks as soon as a second loop (e.g. each test's) contends for it.
_run_slots: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _worker_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k.upper() in _WORKER_ENV_KEYS}


def _slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _run_slots.get(loop)
    if sem is None:
        sem = _run_slots[loop] = asyncio.Semaphore(MAX_CONCURRENT_RUNS)
    return sem


def _posix_limits(cpu_seconds: int, memory_bytes: int | None):
    """preexec_fn for POSIX workers. Limits are inherited by anything the user
    code spawns. Each is best-effort: macOS rejects some, and a failure here
    must not stop the worker from starting."""
    import resource

    def apply() -> None:
        limits = [(resource.RLIMIT_CPU, cpu_seconds)]
        if memory_bytes is not None:
            limits.append((resource.RLIMIT_AS, memory_bytes))
        for which, value in limits:
            with contextlib.suppress(ValueError, OSError):
                resource.setrlimit(which, (value, value))

    return apply


def _kill_tree_pid(pid: int) -> None:
    """Kill `pid` and all of its descendants."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        else:
            # The worker leads its own session (start_new_session), so its
            # process group is exactly the worker and its descendants.
            os.killpg(pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass


async def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill the worker *and* anything it spawned; proc.kill() alone leaves
    grandchildren running after a timeout."""
    if proc.returncode is not None:
        return
    await asyncio.to_thread(_kill_tree_pid, proc.pid)
    with contextlib.suppress(ProcessLookupError):
        proc.kill()


def _communicate_sync(
    cmd: list[str],
    payload: bytes,
    workdir: str,
    timeout_sec: float,
    posix: dict[str, Any],
) -> tuple[bytes, bytes]:
    """Thread-pool fallback when the active event loop cannot spawn subprocesses
    (notably Windows ``SelectorEventLoop`` under ``uvicorn --reload``)."""
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=workdir,
        env=_worker_env(),
        **posix,
    )
    assert proc.stdin and proc.stdout and proc.stderr

    out_buf = bytearray()
    err_buf = bytearray()
    overflow = threading.Event()

    def _drain_capped(stream: Any, buf: bytearray) -> None:
        try:
            while True:
                chunk = stream.read(65536)
                if not chunk:
                    break
                if overflow.is_set():
                    continue
                buf += chunk
                if len(buf) > MAX_OUTPUT_BYTES:
                    overflow.set()
                    _kill_tree_pid(proc.pid)
                    with contextlib.suppress(OSError):
                        proc.kill()
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                stream.close()

    t_out = threading.Thread(target=_drain_capped, args=(proc.stdout, out_buf), daemon=True)
    t_err = threading.Thread(target=_drain_capped, args=(proc.stderr, err_buf), daemon=True)
    t_out.start()
    t_err.start()

    try:
        proc.stdin.write(payload)
        proc.stdin.flush()
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            proc.stdin.close()

    try:
        proc.wait(timeout=timeout_sec)
    except subprocess.TimeoutExpired as exc:
        _kill_tree_pid(proc.pid)
        with contextlib.suppress(OSError):
            proc.kill()
        with contextlib.suppress(Exception):
            proc.wait(timeout=3)
        t_out.join(timeout=2)
        t_err.join(timeout=2)
        raise TimeoutError from exc

    t_out.join(timeout=3)
    t_err.join(timeout=3)
    if overflow.is_set():
        raise _OutputLimitExceeded
    return bytes(out_buf), bytes(err_buf)


class _OutputLimitExceeded(Exception):
    pass


async def _read_capped(
    stream: asyncio.StreamReader, limit: int, proc: asyncio.subprocess.Process
) -> bytes:
    """Read to EOF, killing the worker once output passes `limit`. Draining
    continues after the kill (discarding): until both pipes hit EOF, asyncio
    on Python 3.11 never completes proc.wait()."""
    buf = bytearray()
    over = False
    while chunk := await stream.read(65536):
        if over:
            continue
        buf += chunk
        if len(buf) > limit:
            over = True
            await _kill_tree(proc)
    if over:
        raise _OutputLimitExceeded
    return bytes(buf)


async def _reap(proc: asyncio.subprocess.Process) -> None:
    """After a kill, drain both pipes and wait for exit (see _read_capped),
    giving up after a few seconds rather than hanging the request."""

    async def drain(stream: asyncio.StreamReader | None) -> None:
        while stream is not None and await stream.read(65536):
            pass

    with contextlib.suppress(Exception):
        await asyncio.wait_for(
            asyncio.gather(drain(proc.stdout), drain(proc.stderr), proc.wait()), timeout=5
        )


async def _communicate(proc: asyncio.subprocess.Process, payload: bytes) -> tuple[bytes, bytes]:
    assert proc.stdin and proc.stdout and proc.stderr
    try:
        proc.stdin.write(payload)
        await proc.stdin.drain()
    except (BrokenPipeError, ConnectionResetError):
        pass  # the worker exited early; its stderr says why
    finally:
        proc.stdin.close()
    readers = [
        asyncio.ensure_future(_read_capped(proc.stdout, MAX_OUTPUT_BYTES, proc)),
        asyncio.ensure_future(_read_capped(proc.stderr, MAX_OUTPUT_BYTES, proc)),
    ]
    try:
        out, err = await asyncio.gather(*readers)
    except BaseException:
        # Overflow or timeout: stop the readers so _reap can own the pipes.
        for r in readers:
            r.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        raise
    await proc.wait()
    return out, err


def _failure(status: str, error: str, test_cases: list[dict], runtime_ms: float) -> dict[str, Any]:
    return {
        "status": status,
        "passed_count": 0,
        "total_count": len(test_cases),
        "runtime_ms": runtime_ms,
        "error": error,
        "results": [],
    }


async def _run_worker(
    cmd: list[str],
    code: str,
    test_cases: list[dict],
    test_code: str | None,
    custom_entrypoint: str | None,
    timeout_sec: float,
    spawn_error: str,
    invalid_output_error: str,
    memory_limit_bytes: int | None = None,
    extra_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Runs one worker process over a JSON payload on stdin.

    The worker gets a scrubbed environment and an empty scratch directory as
    its cwd, so neither ``os.environ`` nor a relative path like ``.env`` or
    ``dev.db`` reaches backend secrets. This is NOT a sandbox: the code still
    runs as the backend's OS user and can read any file that user can.

    At most MAX_CONCURRENT_RUNS workers run at once, output is capped at
    MAX_OUTPUT_BYTES, and a timeout kills the worker's whole process tree. On
    POSIX the worker also gets CPU-time and (Python only) address-space
    limits.
    """
    async with _slots():
        return await _run_worker_now(
            cmd,
            code,
            test_cases,
            test_code,
            custom_entrypoint,
            timeout_sec,
            spawn_error,
            invalid_output_error,
            memory_limit_bytes,
            extra_payload,
        )


async def _run_worker_now(
    cmd: list[str],
    code: str,
    test_cases: list[dict],
    test_code: str | None,
    custom_entrypoint: str | None,
    timeout_sec: float,
    spawn_error: str,
    invalid_output_error: str,
    memory_limit_bytes: int | None,
    extra_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = json.dumps({
        **(extra_payload or {}),
        "code": code,
        "test_code": test_code,
        "test_cases": test_cases,
        "custom_entrypoint": custom_entrypoint,
    }).encode("utf-8")

    total_start = time.perf_counter()

    with tempfile.TemporaryDirectory(prefix="code-run-", ignore_cleanup_errors=True) as workdir:
        posix: dict[str, Any] = {}
        if os.name != "nt":
            posix = {
                "start_new_session": True,
                "preexec_fn": _posix_limits(int(timeout_sec) + 1, memory_limit_bytes),
            }
        proc: asyncio.subprocess.Process | None = None
        use_sync_fallback = False
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
                env=_worker_env(),
                **posix,
            )
        except NotImplementedError:
            # Windows SelectorEventLoop (e.g. `uvicorn --reload`) does not implement
            # asyncio subprocess transports; run Popen in a worker thread instead.
            use_sync_fallback = True
        except Exception as e:
            return _failure("Runtime Error", f"{spawn_error}: {e}", test_cases, 0.0)

        try:
            if use_sync_fallback:
                stdout_bytes, stderr_bytes = await asyncio.to_thread(
                    _communicate_sync,
                    cmd,
                    payload,
                    workdir,
                    timeout_sec,
                    posix,
                )
            else:
                assert proc is not None
                stdout_bytes, stderr_bytes = await asyncio.wait_for(
                    _communicate(proc, payload),
                    timeout=timeout_sec,
                )
        except _OutputLimitExceeded:
            if proc is not None:
                await _kill_tree(proc)
                await _reap(proc)
            return _failure(
                "Output Limit Exceeded",
                f"Output Limit Exceeded (> {MAX_OUTPUT_BYTES // (1024 * 1024)} MB)",
                test_cases,
                round((time.perf_counter() - total_start) * 1000.0, 2),
            )
        except TimeoutError:
            if proc is not None:
                await _kill_tree(proc)
                await _reap(proc)
            return {
                "status": "Time Limit Exceeded",
                "passed_count": 0,
                "total_count": len(test_cases),
                "runtime_ms": round(timeout_sec * 1000.0, 2),
                "error": f"Time Limit Exceeded (> {timeout_sec}s)",
                "results": [
                    {
                        "test_index": idx + 1,
                        "passed": False,
                        "input": tc.get("input", {}),
                        "expected": tc.get("expected"),
                        "actual": None,
                        "stdout": "",
                        "error": f"Time Limit Exceeded (> {timeout_sec}s)",
                        "runtime_ms": round(timeout_sec * 1000.0, 2),
                    }
                    for idx, tc in enumerate(test_cases)
                ],
            }
        except Exception as e:
            return _failure("Runtime Error", f"{spawn_error}: {e}", test_cases, 0.0)

    try:
        return json.loads(stdout_bytes.decode("utf-8"))
    except Exception:
        err_msg = stderr_bytes.decode("utf-8", errors="replace").strip() or invalid_output_error
        return _failure(
            "Runtime Error",
            err_msg,
            test_cases,
            round((time.perf_counter() - total_start) * 1000.0, 2),
        )


async def run_python_code(
    code: str,
    test_cases: list[dict],
    test_code: str | None = None,
    custom_entrypoint: str | None = None,
    timeout_sec: float = 3.0,
) -> dict[str, Any]:
    """Executes Python code against a list of test cases in an isolated child subprocess."""
    # -I: ignore PYTHON* variables and keep the cwd/user site off sys.path. The
    # worker is stdlib-only, so it runs by path rather than as `-m app...`.
    return await _run_worker(
        [sys.executable, "-I", str(_PYTHON_WORKER)],
        code,
        test_cases,
        test_code,
        custom_entrypoint,
        timeout_sec,
        spawn_error="Failed to spawn execution worker",
        invalid_output_error="Execution worker returned invalid output.",
        memory_limit_bytes=PYTHON_MEMORY_LIMIT_BYTES,
    )


_CACHED_NODE_BIN: str | None = None


def _resolve_node_bin() -> str:
    global _CACHED_NODE_BIN
    if _CACHED_NODE_BIN is None:
        _CACHED_NODE_BIN = (
            shutil.which("node") or shutil.which("node.exe") or r"C:\Program Files\nodejs\node.EXE"
        )
    return _CACHED_NODE_BIN


async def run_node_code(
    code: str,
    test_cases: list[dict],
    test_code: str | None = None,
    custom_entrypoint: str | None = None,
    timeout_sec: float = 4.0,
    *,
    type_check: bool = False,
    type_tests: str | None = None,
    type_check_tests: bool = False,
) -> dict[str, Any]:
    """Executes TypeScript / JavaScript code against test cases using isolated Node.js worker.

    With ``type_check`` the worker also runs the TypeScript compiler (strict)
    over the code plus ``type_tests``, and reports a "Type Error" status when
    it fails. ``type_check_tests`` type-checks ``test_code`` against the code
    and test harness globals. Loading the compiler takes a moment, so the
    timeout grows.
    """
    node_bin = _resolve_node_bin()
    if type_check or type_check_tests:
        timeout_sec += TYPE_CHECK_EXTRA_SECONDS
    extra: dict[str, Any] = {"timeout_ms": int(max(1.0, timeout_sec) * 1000)}
    if type_check:
        extra["type_check"] = True
        extra["type_tests"] = type_tests or ""
    if type_check_tests:
        extra["type_check_tests"] = True
    return await _run_worker(
        # V8 reserves far more address space than it uses, so Node gets a
        # heap cap instead of RLIMIT_AS.
        [node_bin, "--max-old-space-size=256", str(_NODE_WORKER)],
        code,
        test_cases,
        test_code,
        custom_entrypoint,
        timeout_sec,
        spawn_error="Failed to spawn Node execution worker (is Node.js installed?)",
        invalid_output_error="Node execution worker returned invalid output.",
        extra_payload=extra or None,
    )


async def run_code(
    code: str,
    test_cases: list[dict],
    language: str = "python",
    test_code: str | None = None,
    custom_entrypoint: str | None = None,
    timeout_sec: float = 4.0,
    *,
    type_check: bool = False,
    type_tests: str | None = None,
    type_check_tests: bool = False,
) -> dict[str, Any]:
    """Universal sandbox runner supporting Python, TypeScript, and JavaScript.

    ``type_check`` / ``type_tests`` / ``type_check_tests`` apply to TypeScript and JavaScript only.
    """
    lang = (language or "python").lower().strip()
    if lang in ("typescript", "javascript", "ts", "js"):
        return await run_node_code(
            code=code,
            test_cases=test_cases,
            test_code=test_code,
            custom_entrypoint=custom_entrypoint,
            timeout_sec=timeout_sec,
            type_check=type_check,
            type_tests=type_tests,
            type_check_tests=type_check_tests,
        )
    return await run_python_code(
        code=code,
        test_cases=test_cases,
        test_code=test_code,
        custom_entrypoint=custom_entrypoint,
        timeout_sec=timeout_sec,
    )
