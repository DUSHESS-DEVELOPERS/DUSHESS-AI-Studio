"""Запускать как модуль из корня. Временные веса удаляются вместе с тестовым каталогом."""

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path


def main():
    with tempfile.TemporaryDirectory() as d:
        os.environ["DUSHESS_DATA"] = d
        from backend import store
        from backend.training import studio

        store.init()
        studio.dataset("test.jsonl").write_text(
            '{"question":"Привет","answer":"Добрый день!"}\n', encoding="utf-8"
        )

        async def check():
            original = None
            previous = ""
            for lora in (False, True, True):
                studio.start(
                    studio.Job(
                        source="file",
                        file="test.jsonl",
                        dim=16,
                        heads=2,
                        layers=1,
                        width=32,
                        epochs=1,
                        resume=False,
                        lora=lora,
                        base_adapter=previous,
                    )
                )
                await asyncio.wait_for(studio.task, 180)
                print("LoRA", lora, studio.state, flush=True)
                assert studio.state["phase"] == "done"
                if lora:
                    current = studio.state["adapter"]
                    assert previous != current
                    assert 0 <= studio.state["accuracy"] <= 1
                    assert studio.state["curve"][-1][1] == studio.state["loss"]

                    def digest(name):
                        return hashlib.sha256(
                            (
                                studio.adapter_path(name) / "adapter_model.safetensors"
                            ).read_bytes()
                        ).digest()

                    if previous:
                        assert studio.state["base_adapter"] == previous
                        assert original == digest(previous)
                        assert digest(current) != original
                    original = digest(current)
                    previous = current

        source = (
            Path(__file__).resolve().parents[1] / "data/models/Qwen2.5-0.5B-Instruct"
        )
        target = Path(d) / "models" / source.name
        target.mkdir()
        for f in source.iterdir():
            (target / f.name).hardlink_to(f)
        asyncio.run(check())


if __name__ == "__main__":
    main()
