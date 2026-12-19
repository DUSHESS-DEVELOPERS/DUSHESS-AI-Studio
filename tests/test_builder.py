"""Запуск из корня проекта: python -m unittest discover -s tests."""

import json
import unittest
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import backend.training.builder as builder


class BuilderTests(unittest.TestCase):
    def test_source_formats(self) -> None:
        question = "Как правильно подготовиться к путешествию?"
        answer = "Проверьте документы и составьте список вещей."
        for row in (
            {
                "conversation": [
                    {"role": "user", "content": question},
                    {"role": "assistant", "content": answer},
                ]
            },
            {
                "conversations": [
                    {"from": "human", "value": question},
                    {"from": "gpt", "value": answer},
                ]
            },
            {"dialogue": [question, answer, "Что ещё?", "Проверьте прогноз."]},
            {"instruction": question, "input": None, "output": answer},
        ):
            self.assertTrue(builder.is_valid_dialogue(builder.normalize_messages(row)))

    def test_invalid_rows(self) -> None:
        for row in (
            None,
            {"conversation": [None, 42]},
            {"dialogue": ["а"]},
            {"prompt": "English text " * 10, "response": "Only English."},
            {
                "messages": [
                    {"role": "system", "content": "а" * 60},
                    {"role": "assistant", "content": "ответ"},
                ]
            },
        ):
            self.assertFalse(builder.is_valid_dialogue(builder.normalize_messages(row)))

    def test_byte_limit_and_deduplication(self) -> None:
        messages = builder.normalize_messages({"dialogue": ["Привет", "Добрый день!"]})
        stream = BytesIO()
        writer = builder.Writer(stream, 4096)
        writer.add(messages)
        size = len(stream.getvalue())
        self.assertEqual(writer.size, size)
        writer.add(
            builder.normalize_messages({"prompt": "Привет", "response": "Добрый день!"})
        )
        self.assertEqual(writer.duplicates, 1)
        second = builder.Writer(BytesIO(), 3 * size - 1)
        second.add(messages, 3)
        self.assertEqual(second.records, 2)
        self.assertEqual(second.size, 2 * size)

    def test_local_and_failure_safety(self) -> None:
        with TemporaryDirectory() as folder:
            core = Path(folder) / "input.jsonl"
            output = Path(folder) / "out.jsonl"
            core.write_text(
                '{"dialogue":["Как дела?","Хорошо!"]}\n', encoding="utf-8-sig"
            )
            builder.build(core, output, 4096, 3, True)
            saved = output.read_bytes()
            self.assertEqual(len(saved.splitlines()), 3)
            self.assertNotIn(b"\r", saved)
            self.assertEqual(
                json.loads(saved.splitlines()[0])["messages"][0]["role"], "user"
            )
            with self.assertRaises(FileExistsError):
                builder.build(core, output, 4096, 1, True)
            with patch.object(builder, "append_sources"):
                with self.assertRaises(RuntimeError):
                    builder.build(core, output, 4096, 1, False, overwrite=True)
            core.write_text("{broken", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "строка 1"):
                builder.build(core, output, 4096, 1, True, overwrite=True)
            self.assertEqual(saved, output.read_bytes())


if __name__ == "__main__":
    unittest.main()
