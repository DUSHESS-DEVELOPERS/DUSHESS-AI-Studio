"""Изолированный процесс WASI. Гостю открыта только копия стандартной библиотеки."""

import hashlib
import json
import sys
import tempfile
import zipfile
from pathlib import Path

import wasmtime as w

RUNTIME = Path(__file__).resolve().parents[2] / "data/runtime/python.zip"
SHA = "b8a63559c56760bbdc310dedb74fd69d10bcbafae26b705bea0ad353ad256888"


def execute():
    request = json.load(sys.stdin)
    config = w.Config()
    config.consume_fuel = True
    config.cranelift_opt_level = "none"
    engine = w.Engine(config)
    linker = w.Linker(engine)
    linker.define_wasi()
    with tempfile.TemporaryDirectory() as sandbox:
        with RUNTIME.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != SHA:
                raise ValueError("SHA-256")
            with zipfile.ZipFile(stream) as archive:
                std = Path(sandbox) / "lib/python3.15"
                (std / "lib-dynload").mkdir(parents=True)
                (std / "os.py").write_bytes(archive.read("lib/python3.15/os.py"))
                module = w.Module(engine, archive.read("python.wasm"))
                with zipfile.ZipFile(Path(sandbox) / "stdlib.zip", "w") as lib:
                    for name in archive.namelist():
                        if name.startswith("lib/python3.15/") and name.endswith(".py"):
                            lib.writestr(
                                name.removeprefix("lib/python3.15/"), archive.read(name)
                            )
        store = w.Store(engine)
        store.set_limits(memory_size=160 * 1024**2)
        store.set_fuel(4_000_000_000)
        cfg = w.WasiConfig()
        cfg.preopen_dir(sandbox, "/runtime", fs_mutable=False)
        cfg.env = [
            ("PYTHONPATH", "/runtime/stdlib.zip"),
            ("PYTHONUTF8", "1"),
            ("PYTHONHOME", "/runtime"),
        ]
        cfg.inherit_stdout()
        cfg.inherit_stderr()
        code = (
            "import json\nsrc,fn,args=json.loads("
            + repr(json.dumps(request))
            + ")\nscope={}\nexec(compile(src,'tool.py','exec'),scope)\nprint(json.dumps(scope[fn](**args),ensure_ascii=False))"
        )
        cfg.argv = ["python", "-S", "-B", "-u", "-c", code]
        store.set_wasi(cfg)
        instance = linker.instantiate(store, module)
        try:
            start = instance.exports(store)["_start"]
            if not isinstance(start, w.Func):
                raise TypeError("Invalid WASM entry point")
            start(store)
        except w.ExitTrap as exc:
            if exc.code:
                raise SystemExit(exc.code)
        finally:
            store.close()


if __name__ == "__main__":
    execute()
