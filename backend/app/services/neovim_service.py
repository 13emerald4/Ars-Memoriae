"""Local-only Neovim (nvim.exe) handoff service for Ars Memoriae IDE.

Allows the user on localhost to open the current editor buffer in their real
local Neovim installation (with their init.lua, plugins, and LSP) and pull
saved edits back into the browser IDE safely without arbitrary shell access.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

log = logging.getLogger(__name__)

_LANG_EXTENSIONS: dict[str, str] = {
    "python": ".py",
    "py": ".py",
    "python3": ".py",
    "typescript": ".ts",
    "ts": ".ts",
    "tsx": ".tsx",
    "javascript": ".js",
    "js": ".js",
    "jsx": ".jsx",
    "rust": ".rs",
    "go": ".go",
    "java": ".java",
    "c": ".c",
    "cpp": ".cpp",
    "sql": ".sql",
    "html": ".html",
    "css": ".css",
    "json": ".json",
    "markdown": ".md",
    "md": ".md",
}

_WINDOWS_FALLBACK_PATHS = (
    Path(r"C:\Program Files\Neovim\bin\nvim.exe"),
    Path(r"C:\Program Files (x86)\Neovim\bin\nvim.exe"),
)

_MAX_SESSIONS = 32


@dataclass
class NeovimSession:
    session_id: str
    user_id: uuid.UUID
    file_path: Path
    language: str
    title: str
    opened_with: str
    created_at: datetime


def _temp_root() -> Path:
    root = Path(tempfile.gettempdir()) / "ars-memoriae-nvim"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _sanitize_title(raw: str | None) -> str:
    cleaned = re.sub(r"[^\w\s.\-]", "", (raw or "Ars Memoriae")).strip()
    return (cleaned[:48] or "Ars Memoriae").strip()


def _extension_for_language(language: str | None) -> str:
    key = (language or "python").strip().lower()
    return _LANG_EXTENSIONS.get(key, ".txt")


def find_nvim_executable() -> str | None:
    found = shutil.which("nvim")
    if found:
        return found
    if sys.platform == "win32":
        for candidate in _WINDOWS_FALLBACK_PATHS:
            if candidate.is_file():
                return str(candidate)
    return None


def get_nvim_version(executable: str) -> str | None:
    try:
        proc = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        first_line = (proc.stdout or "").splitlines()
        return first_line[0].strip() if first_line else None
    except Exception:
        return None


class NeovimService:
    def __init__(self) -> None:
        self._sessions: dict[str, NeovimSession] = {}

    def status(self, user_id: uuid.UUID | None = None) -> dict[str, object]:
        exe = find_nvim_executable()
        active_count = (
            sum(1 for s in self._sessions.values() if s.user_id == user_id)
            if user_id is not None
            else len(self._sessions)
        )
        return {
            "available": exe is not None,
            "executable": exe,
            "version": get_nvim_version(exe) if exe else None,
            "active_sessions": active_count,
        }

    def _evict_oldest_if_needed(self) -> None:
        while len(self._sessions) >= _MAX_SESSIONS:
            oldest_key = min(self._sessions, key=lambda k: self._sessions[k].created_at)
            old = self._sessions.pop(oldest_key, None)
            if old:
                try:
                    old.file_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def open_buffer(
        self,
        *,
        user_id: uuid.UUID,
        code: str,
        language: str = "python",
        title: str | None = None,
    ) -> NeovimSession:
        exe = find_nvim_executable()
        if not exe:
            raise RuntimeError("Local Neovim (nvim) executable was not found on this machine.")

        self._evict_oldest_if_needed()

        session_id = uuid.uuid4().hex
        ext = _extension_for_language(language)
        safe_title = _sanitize_title(title)
        slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", safe_title.lower()).strip("_")[:24] or "buffer"
        file_path = _temp_root() / f"{slug}_{session_id[:8]}{ext}"
        file_path.write_text(code, encoding="utf-8", newline="\n")

        opened_with = "nvim"
        if sys.platform == "win32":
            wt = shutil.which("wt.exe") or shutil.which("wt")
            if wt:
                opened_with = "wt.exe"
                subprocess.Popen(
                    [wt, "-w", "0", "nt", "--title", f"nvim: {safe_title}", exe, str(file_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            else:
                opened_with = "console"
                subprocess.Popen(
                    [exe, str(file_path)],
                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
                    close_fds=True,
                )
        elif sys.platform == "darwin":
            opened_with = "open"
            subprocess.Popen(
                ["open", "-a", "Terminal", exe, str(file_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        else:
            term = shutil.which("x-terminal-emulator") or shutil.which("kitty") or shutil.which("alacritty")
            if term:
                opened_with = os.path.basename(term)
                subprocess.Popen(
                    [term, "-e", exe, str(file_path)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    close_fds=True,
                )
            else:
                file_path.unlink(missing_ok=True)
                raise RuntimeError("No supported terminal emulator found to launch nvim.")

        session = NeovimSession(
            session_id=session_id,
            user_id=user_id,
            file_path=file_path,
            language=language,
            title=safe_title,
            opened_with=opened_with,
            created_at=datetime.now(UTC),
        )
        self._sessions[session_id] = session
        log.info("Opened local Neovim session %s via %s", session_id[:8], opened_with)
        return session

    def read_session(self, user_id: uuid.UUID, session_id: str) -> dict[str, object] | None:
        session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            return None
        if not session.file_path.is_file():
            return None
        content = session.file_path.read_text(encoding="utf-8")
        stat = session.file_path.stat()
        return {
            "session_id": session.session_id,
            "code": content,
            "file_path": str(session.file_path),
            "language": session.language,
            "mtime": stat.st_mtime,
            "updated_at": datetime.fromtimestamp(stat.st_mtime, tz=UTC).isoformat(),
        }

    def close_session(self, user_id: uuid.UUID, session_id: str) -> bool:
        session = self._sessions.get(session_id)
        if session is None or session.user_id != user_id:
            return False
        self._sessions.pop(session_id, None)
        try:
            session.file_path.unlink(missing_ok=True)
        except OSError:
            pass
        return True


neovim_service = NeovimService()
