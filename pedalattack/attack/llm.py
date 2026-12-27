"""Calls the Claude CLI (`claude -p`) with every tool switched off: it can only answer with text. Uses whatever login
the CLI already has; no API key is read or stored here."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile


class LlmError(RuntimeError):
    pass


def ask(prompt: str, system: str, model: str | None = None, effort: str | None = None, timeout: float = 900) -> tuple[str, float]:
    """(answer text, cost in USD as reported by the CLI)."""
    exe = shutil.which("claude")
    if not exe:
        raise LlmError("the `claude` command was not found. Install Claude Code and log in first.")
    cmd = [exe, "-p", "--safe-mode", "--tools", "", "--strict-mcp-config", "--no-session-persistence",
           "--output-format", "json", "--system-prompt", system]
    cmd += ["--model", model] if model else []
    cmd += ["--effort", effort] if effort else []
    env = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_ENTRYPOINT")}
    with tempfile.TemporaryDirectory() as empty:
        try:
            proc = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=empty, env=env)
        except subprocess.TimeoutExpired as exc:
            raise LlmError(f"claude did not answer within {timeout:.0f} s") from exc
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise LlmError(f"claude failed (exit {proc.returncode}): {(proc.stderr or proc.stdout).strip()[:500]}") from exc
    if data.get("is_error") or proc.returncode:
        raise LlmError(f"claude reported an error: {str(data.get('result'))[:500]}")
    return data.get("result", ""), float(data.get("total_cost_usd") or 0.0)
