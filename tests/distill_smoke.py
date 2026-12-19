"""Один цикл «локальная Qwen → DUSHESS-AI → Qwen» с отдельной базой и без дообучения."""

import asyncio
import json
import os
import shutil
import tempfile
from pathlib import Path


def main():
    source = Path(__file__).resolve().parents[1] / "data" / "models"
    with tempfile.TemporaryDirectory() as d:
        os.environ["DUSHESS_DATA"] = d
        from backend import store
        from backend.config import DATA, defaults
        from backend.training import studio

        model = source / "Qwen2.5-0.5B-Instruct"
        local = DATA / "models" / model.name
        local.mkdir()
        for file in model.iterdir():
            if file.is_file():
                (local / file.name).hardlink_to(file)
        if (source / "dushess.pth").is_file():
            shutil.copyfile(source / "dushess.pth", DATA / "models" / "dushess.pth")
        store.init()
        cfg = defaults()
        for p in cfg.providers:
            if p.kind in ("local", "mini"):
                p.temp = 0
        store.put("settings", cfg.model_dump())

        async def run():
            if not (DATA / "models" / "dushess.pth").is_file():
                studio.dataset("seed.jsonl").write_text(
                    json.dumps(
                        {"question": "Сколько будет 1 + 1?", "answer": "Получится 2."}
                    ),
                    encoding="utf-8",
                )
                studio.start(
                    studio.Job(
                        source="file",
                        file="seed.jsonl",
                        dim=32,
                        heads=2,
                        layers=1,
                        width=32,
                        epochs=20,
                    )
                )
                await asyncio.wait_for(studio.task, 180)
                assert studio.state["phase"] == "done", studio.state
            studio.start(
                studio.Job(
                    source="distill",
                    teacher="local",
                    student="mini",
                    count=1,
                    query="Составь короткий пример на сложение чисел до 10 на русском языке.",
                )
            )
            await asyncio.wait_for(studio.task, 240)
            assert studio.state["phase"] == "done", studio.state
            assert studio.state["completed"] == 1
            row = json.loads(studio.dataset(studio.state["file"]).read_text("utf8"))
            assert all(
                row[field].strip()
                for field in ("question", "answer", "critique", "student")
            )
            assert 0 <= row["score"] <= 100
            print(
                "Получен пример", row["question"], row["answer"], "Оценка", row["score"]
            )

        asyncio.run(run())


if __name__ == "__main__":
    main()
