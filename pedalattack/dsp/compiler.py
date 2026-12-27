"""Runs the AssemblyScript compiler with the flags VibePlugin uses."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FLAGS = ["--optimizeLevel", "3", "--shrinkLevel", "0", "--runtime", "minimal", "--bindings", "raw",
         "--initialMemory", "16", "--maximumMemory", "4096", "--use", "abort="]


class CompileError(RuntimeError):
    pass


def asc_path() -> Path:
    return Path(os.environ.get("ASC", REPO / "node_modules" / "assemblyscript" / "bin" / "asc.js"))


def compile_wasm(source: str, checked: bool = False) -> bytes:
    """checked: keep bounds checks, so an out-of-range index traps instead of corrupting memory silently."""
    node = shutil.which("node")
    if not node or not asc_path().exists():
        raise CompileError("the AssemblyScript compiler is missing: install Node.js, then run `npm install` in the repository")
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "input.ts").write_text(source)
        cmd = [node, str(asc_path()), "input.ts", "--outFile", "output.wasm", *FLAGS, *([] if checked else ["--noAssert"])]
        proc = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=120)
        out = Path(tmp) / "output.wasm"
        if proc.returncode or not out.exists():
            raise CompileError((proc.stderr or proc.stdout).strip()[:2000])
        return out.read_bytes()
