"""Проверки учебных заданий, редактора и контекста в отдельном каталоге."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import store
from backend.config import defaults
from backend.training import lessons, library, studio


def sample(question="Сколько будет 2 + 3?"):
    return json.dumps(dict(question=question, answer="4"))


def review(score=80):
    return json.dumps(dict(answer="5", critique="Проверь сумму", score=score))


class Studio(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "datasets").mkdir()
        for module, key, value in [
            (store, "DB", self.root / "database"),
            (store, "DATA", self.root),
            (studio, "DATA", self.root),
            (studio, "state", dict(phase="idle", log=[])),
            (studio, "task", None),
            (studio, "suspended", asyncio.Event()),
            (lessons, "MODEL", self.root / "mini.pth"),
        ]:
            self.enterContext(patch.object(module, key, value))
        studio.suspended.set()
        store.init()
        cfg = defaults()
        self.student = next(x for x in cfg.providers if x.id == "lite")
        self.student.model = "Student"
        teacher = next(x for x in cfg.providers if x.id == "custom")
        teacher.model = "Mentor"
        teacher.url = self.student.url
        store.put("settings", cfg.model_dump())

    def job(self, **args):
        return studio.Job.model_validate(
            (
                dict(
                    source="self",
                    teacher="custom",
                    student="lite",
                    count=1,
                    query="Арифметика",
                )
                | args
            )
        )

    def saved(self):
        return list(library.examples(studio.dataset(studio.state["file"])))

    async def test_self_review_and_quality(self):
        with patch.object(
            studio,
            "collect",
            side_effect=[
                sample(),
                review(),
                sample("СКОЛЬКО будет 2+3!"),
                sample("Сколько будет 2 - 3?"),
                review(20),
                "{}",
            ],
        ) as ask:
            await studio.distill(
                self.job(source="distill", student="custom", count=4, min_score=50)
            )
        self.assertEqual(studio.state["mode"], "self")
        self.assertEqual(ask.await_count, 6)
        self.assertEqual(studio.state["skipped"], 3)
        (row,) = self.saved()
        self.assertEqual((row["draft"], row["answer"], row["score"]), ("4", "5", 80))
        self.assertNotIn("student", row)
        self.assertEqual(studio.state["average_score"], 80)
        self.assertIn(
            "Арифметика",
            json.loads(ask.await_args_list[1].args[1][0]["content"])["requirements"],
        )

    async def test_rejected_does_not_train(self):
        with (
            patch.object(studio, "collect", side_effect=[sample(), "3", review(0)]),
            patch.object(studio, "train") as train,
        ):
            studio.start(
                self.job(
                    source="coach",
                    student="local",
                    lora=True,
                    finetune=True,
                    min_score=1,
                )
            )
            await studio.task
            train.assert_not_awaited()
        self.assertEqual(studio.state["phase"], "failed")
        self.assertFalse(list((self.root / "datasets").iterdir()))

    async def test_coach_on_one_endpoint(self):
        with patch.object(
            studio,
            "collect",
            side_effect=[
                sample(),
                "3",
                review(),
                sample("Сколько будет 3 + 2?"),
                "5",
                review(100),
            ],
        ) as ask:
            await studio.distill(
                self.job(
                    source="coach", count=2, teacher="lite", teacher_model="Temporary"
                )
            )
        self.assertEqual(
            [a.args[0].model for a in ask.await_args_list],
            ["Temporary", "Student", "Temporary"] * 2,
        )
        self.assertIn("Проверь сумму", ask.await_args_list[3].args[1][0]["content"])
        self.assertIn("Проверь сумму", ask.await_args_list[4].args[2])
        self.assertEqual(studio.state["average_score"], 90)
        self.assertEqual(self.saved()[0]["student"], "3")
        self.assertEqual(
            next(p for p in store.settings().providers if p.id == "lite").model,
            "Student",
        )
        self.assertFalse(library.profiles(store.settings().providers))

    async def test_invalid_before_generation(self):
        for config in [
            dict(source="coach", teacher="local"),
            dict(source="coach", teacher="lite"),
            dict(source="coach", finetune=True),
            dict(source="coach", student="mini", finetune=False),
            dict(
                source="coach",
                student="local",
                finetune=True,
                lora=True,
                base_adapter="lora-999",
            ),
            dict(
                source="coach",
                student="local",
                finetune=True,
                lora=True,
                base_adapter="../x",
            ),
            dict(query=" \n"),
            dict(count=501),
            dict(teacher="mini"),
        ]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                studio.start(self.job(**config))
        self.assertIsNone(studio.task)

    async def test_partial_failure(self):
        with patch.object(
            studio, "collect", side_effect=[sample(), review(), TimeoutError()]
        ):
            studio.start(self.job(count=2))
            await studio.task
        self.assertEqual(studio.state["phase"], "failed")
        self.assertEqual(len(self.saved()), 1)
        self.assertEqual(store.get("last_job", {})["file"], studio.state["file"])

    async def test_pause_resume_and_stop(self):
        started = asyncio.Event()

        async def answer(*args):
            if studio.state["calls"] == 1:
                return sample()
            if studio.state["calls"] == 2:
                return review()
            started.set()
            await asyncio.Event().wait()

        with patch.object(studio, "collect", side_effect=answer) as ask:
            studio.start(self.job(count=3))
            studio.control("pause")
            await asyncio.sleep(0)
            self.assertEqual(studio.state["phase"], "paused")
            ask.assert_not_awaited()
            with self.assertRaises(ValueError):
                studio.start(self.job())
            studio.control("resume")
            await asyncio.wait_for(started.wait(), 3)
            studio.control("stop")
            await asyncio.wait_for(studio.task, 3)
        self.assertEqual(store.get("last_job", {})["phase"], "stopped")
        self.assertEqual(len(self.saved()), 1)

    def test_revision_on_multiple_pages(self):
        rows = [dict(question=f"Запрос {i}", answer=f"Ответ {i}") for i in range(13)]
        name = library.save(library.Edition.model_validate({"pairs": rows}))["name"]
        version = library.preview(name)["revision"]
        update = library.Revision(
            name=name,
            revision=version,
            edits={
                0: None,
                11: library.Pair(question="Исправленный вопрос", answer="Проверено"),
            },
        )
        copy = library.revise(update)["name"]
        saved = list(library.examples(studio.dataset(copy)))
        self.assertEqual(len(saved), 12)
        self.assertEqual(saved[10]["answer"], "Проверено")
        self.assertEqual(saved[0]["question"], "Запрос 1")
        self.assertEqual(library.preview(name, 10)["items"][1]["answer"], "Ответ 11")
        with studio.dataset(name).open("a") as out:
            out.write("\n")
        with self.assertRaises(ValueError):
            library.revise(update)

    def test_branch_duplicates_and_profile_update(self):
        file = library.save(
            library.Edition(
                prefer_last=True,
                pairs=[
                    library.Pair(question="Сумма 2+3?", answer="4"),
                    library.Pair(question="сумма 2 + 3!", answer="5"),
                ],
            )
        )
        self.assertEqual(file["count"], 1)
        p = self.student
        req = library.Profile(
            provider=p.id,
            model=p.model,
            url=p.url,
            file=file["name"],
            instruction="Проверь",
        )
        library.configure(req)
        self.assertEqual(library.context(p, "Сумма 2+3?")[1][-1]["content"], "5")
        with studio.dataset(file["name"]).open("a") as out:
            out.write("\n")
        self.assertFalse(library.profiles([p]))
        self.assertEqual(library.context(p, "Сумма 2+3?"), ("", []))

    def test_preview_copy_and_scope(self):
        pairs = [dict(question=f"Запрос {i}", answer=f"Ответ {i}") for i in range(12)]
        name = library.save(library.Edition.model_validate({"pairs": pairs}))["name"]
        first = library.preview(name)
        self.assertTrue(first["more"])
        self.assertEqual(len(first["items"]), 10)
        last = library.preview(name, 10)
        self.assertFalse(last["more"])
        self.assertEqual(last["items"], pairs[-2:])
        last["items"][0]["answer"] = "Правка"
        copy = library.save(library.Edition.model_validate({"pairs": last["items"]}))[
            "name"
        ]
        self.assertNotEqual(name, copy)
        self.assertEqual(library.preview(name, 10)["items"][0]["answer"], "Ответ 10")
        with self.assertRaises(ValueError):
            library.save(
                library.Edition.model_validate({"pairs": [pairs[0], pairs[0]]})
            )
        p = self.student
        req = library.Profile(
            provider=p.id, model=p.model, url=p.url, file=name, instruction="Кратко"
        )
        library.configure(req)
        self.assertIn(p.id, library.profiles([p]))
        instruction, messages = library.context(p, "Запрос 10?")
        self.assertEqual(instruction, "Кратко")
        self.assertEqual(len(messages), 6)
        self.assertEqual(messages[1]["content"], "Ответ 10")
        self.assertEqual(library.context(p, "Небо"), ("Кратко", []))
        for field in ("model", "url", "id"):
            self.assertEqual(
                library.context(p.model_copy(update={field: "changed"}), "Запрос 10"),
                ("", []),
            )
        with self.assertRaises(ValueError):
            library.configure(req.model_copy(update={"url": "https://example.org"}))
        library.configure(req.model_copy(update={"file": ""}))
        self.assertEqual(library.context(p, "Запрос 10"), ("", []))
