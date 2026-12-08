"""Drive the local signed-in OpenAI Codex CLI (backing ChatGPT.app / com.openai.codex)."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Optional

from .automation import BridgeError, RESPONSE_TIMEOUT_SECONDS


DEFAULT_CODEX_BIN = Path("/Users/tommy/.local/bin/codex")
ALLOWED_SANDBOXES = frozenset({"read-only", "workspace-write", "danger-full-access"})
DEFAULT_SANDBOX = "read-only"

SubprocessRunner = Callable[..., subprocess.CompletedProcess]


def _default_codex_bin() -> Path:
    env_bin = os.environ.get("MAC_AI_BRIDGE_CODEX_BIN", "").strip()
    if env_bin:
        return Path(env_bin)
    found = shutil.which("codex")
    if found:
        return Path(found)
    return DEFAULT_CODEX_BIN


def _resolve_sandbox(sandbox: Optional[str] = None) -> str:
    raw = sandbox if sandbox is not None else os.environ.get("MAC_AI_BRIDGE_CODEX_SANDBOX", "")
    value = raw.strip() or DEFAULT_SANDBOX
    if value not in ALLOWED_SANDBOXES:
        allowed = ", ".join(sorted(ALLOWED_SANDBOXES))
        raise BridgeError(f"Invalid Codex sandbox mode {value!r}; expected one of: {allowed}")
    return value


def _resolve_cwd(cwd: Optional[Path] = None) -> Optional[Path]:
    if cwd is not None:
        return cwd
    env_cwd = os.environ.get("MAC_AI_BRIDGE_CODEX_CWD", "").strip()
    if env_cwd:
        return Path(env_cwd)
    return None


def ask_codex(
    prompt: str,
    *,
    codex_bin: Optional[Path] = None,
    sandbox: Optional[str] = None,
    cwd: Optional[Path] = None,
    timeout_seconds: int = RESPONSE_TIMEOUT_SECONDS,
    runner: Optional[SubprocessRunner] = None,
) -> str:
    """Send a prompt to the local signed-in Codex CLI and return its final reply."""
    if not isinstance(prompt, str) or not prompt.strip():
        raise BridgeError("Prompt must be a non-empty string")
    binary = codex_bin or _default_codex_bin()
    if runner is None and not binary.is_file():
        raise BridgeError(
            "codex CLI was not found; install it or put it on PATH "
            f"(expected {DEFAULT_CODEX_BIN})"
        )
    sandbox_mode = _resolve_sandbox(sandbox)
    workdir = _resolve_cwd(cwd)
    if workdir is not None and runner is None and not workdir.is_dir():
        raise BridgeError(f"Codex working directory was not found: {workdir}")

    run = runner or subprocess.run
    with tempfile.TemporaryDirectory(prefix="mac-ai-bridge-codex-") as tmpdir:
        output_file = Path(tmpdir) / "last-message.txt"
        command = [
            str(binary),
            "exec",
            "--skip-git-repo-check",
            "--sandbox",
            sandbox_mode,
            "--color",
            "never",
            "--output-last-message",
            str(output_file),
            "-",
        ]
        try:
            completed = run(
                command,
                input=prompt,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                cwd=str(workdir) if workdir is not None else None,
            )
        except subprocess.TimeoutExpired as exc:
            raise BridgeError(
                f"Timed out waiting for Codex reply after {timeout_seconds} seconds"
            ) from exc
        except OSError as exc:
            raise BridgeError(f"Could not run codex CLI at {binary}") from exc

        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout or "codex exec failed").strip()
            raise BridgeError(f"Codex failed (exit {completed.returncode}): {detail}")

        reply = ""
        if output_file.is_file():
            reply = output_file.read_text(encoding="utf-8", errors="replace").strip()
        if not reply:
            reply = (completed.stdout or "").strip()
        if not reply:
            raise BridgeError("Codex returned no readable response text")
        return reply
