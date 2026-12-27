"""Plays audio through a compiled module with wasmtime. A candidate imports nothing, so it cannot reach files,
the network or anything else on this computer; its memory is its own."""
from __future__ import annotations

import ctypes

import numpy as np
import wasmtime

BLOCK = 8192
MEMORY_LIMIT = 512 << 20


class Module:
    def __init__(self, wasm: bytes) -> None:
        engine = wasmtime.Engine()
        self.module = wasmtime.Module(engine, wasm)
        if self.module.imports:
            raise ValueError("the module imports " + ", ".join(f"{i.module}.{i.name}" for i in self.module.imports)
                             + "; it must be self-contained")
        self.engine = engine
        self.store = wasmtime.Store(engine)
        self.store.set_limits(memory_size=MEMORY_LIMIT)
        self.exports = wasmtime.Instance(self.store, self.module, []).exports(self.store)

    def _call(self, name: str, *args):
        return self.exports[name](self.store, *args)

    def _floats(self, ptr: int, count: int) -> np.ndarray:
        memory = self.exports["memory"]
        address = ctypes.addressof(memory.data_ptr(self.store).contents) + ptr
        return np.ctypeslib.as_array((ctypes.c_float * count).from_address(address))

    def render(self, x: np.ndarray, rate: int, params, block: int = BLOCK) -> np.ndarray:
        """Mono `x` in (on both channels), (len(x), 2) out. Every call starts from cleared state."""
        self._call("init", float(rate), BLOCK, 2)
        values = self._floats(self._call("getParamsPtr"), 64)
        values[: len(params)] = params
        inp = self._floats(self._call("getInputPtr"), 2 * BLOCK)
        out = self._floats(self._call("getOutputPtr"), 2 * BLOCK)
        y = np.empty((len(x), 2), dtype=np.float64)
        for start in range(0, len(x), block):
            chunk = x[start: start + block]
            n = len(chunk)
            inp[:n] = chunk
            inp[BLOCK: BLOCK + n] = chunk
            self._call("process", n)
            y[start: start + n, 0] = out[:n]
            y[start: start + n, 1] = out[BLOCK: BLOCK + n]
        return y
