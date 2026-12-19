import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import torch

from backend.tools.native import calculate, search_document
from backend.training.dataset import prepare
from backend.training.engine import (
    Plan,
    Run,
    TokenDataset,
    extend_model,
    merge_vocab,
    read_checkpoint,
)
from backend.training.sources import repository


class LocalTests(unittest.TestCase):
    def test_repository_names(self) -> None:
        self.assertEqual(
            repository("https://github.com/pallets/flask.git", True), "pallets/flask"
        )
        self.assertEqual(
            repository("https://huggingface.co/datasets/d0rj/ru-instruct", False),
            "d0rj/ru-instruct",
        )
        for repo in ("../../private", "file:///x/y", "https://other.example.org/x/y"):
            with self.assertRaises(ValueError):
                repository(repo, True)

    def test_continual_training(self) -> None:
        first = prepare(b'{"question":"Hi","answer":"Hello!"}', False)
        second = prepare(b'{"question":"New","answer":"Hello again!"}', False)
        plan = Plan(1, 16, 2, 1, 16, 2, 0.001, False, "QA")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "model.pth"
            Run(plan, path).execute(first)
            before = path.read_bytes()
            old = read_checkpoint(path)
            vocab = merge_vocab(old["token2int"], second.vocab)
            model = extend_model(old, len(vocab))
            for key, tensor in old["state_dict"].items():
                self.assertTrue(
                    torch.equal(model.state_dict()[key][: len(tensor)], tensor)
                )
            job = Run(plan, path)
            with patch.object(job, "measure", side_effect=[3.0, 1.0, 2.0, 1.5]):
                job.execute(second)
            self.assertEqual(job.snapshot().phase, "retained", job.snapshot().error)
            self.assertEqual(path.read_bytes(), before)
            job = Run(plan, path)
            with patch.object(job, "measure", side_effect=[3.0, 1.0, 2.0, 0.9]):
                job.execute(second)
            self.assertEqual(job.snapshot().phase, "done", job.snapshot().error)
            saved = read_checkpoint(path)
            self.assertEqual(saved.get("generation"), 2)
            self.assertEqual(saved["token2int"], vocab)
            self.assertEqual(path.with_suffix(".previous.pth").read_bytes(), before)

    def test_arithmetic(self) -> None:
        self.assertEqual(calculate("(125 + 15) * 2"), "280")
        self.assertEqual(calculate("2^3 + 0,5"), "8.5")
        for expression in ("print(1)", "2^1000", "1/0"):
            with self.assertRaises((ArithmeticError, ValueError)):
                calculate(expression)

    def test_passages(self) -> None:
        result = search_document(
            "Расписание\nПонедельник: история\nСреда: история", "история среда"
        )
        self.assertEqual(result[0][0], 3)
        self.assertFalse(search_document("document", "unknown"))

    def test_long_context(self) -> None:
        corpus = prepare(
            b'{"question":"Hello","answer":"one two three four five six seven eight"}',
            True,
        )
        bot = corpus.vocab["<BOT>"]
        dataset = TokenDataset(corpus.samples, 5, bot)
        ids = corpus.samples[0]
        seen: list[int] = []
        for i in range(len(dataset)):
            x, y = dataset[i]
            self.assertEqual(x.numel(), 5)
            self.assertEqual(y.numel(), 5)
            seen.extend(int(token.item()) for token in y[y != -100])
        self.assertEqual(seen, list(ids[ids.index(bot) + 1 :]))

    def test_training_and_cancel(self) -> None:
        data = prepare(b'{"question":"Hello","answer":"Hello friend!"}\n' * 10, True)
        plan = Plan(2, 16, 2, 1, 16, 10, 0.001, True, "QA", resume=False)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "weights.pth"
            path.write_bytes(b"original")
            job = Run(plan, path)
            job.control("stop")
            job.execute(data)
            self.assertEqual(job.snapshot().phase, "stopped")
            self.assertEqual(path.read_bytes(), b"original")
            job = Run(plan, path)
            job.execute(data)
            state = job.snapshot()
            self.assertEqual(state.phase, "done", state.error)
            self.assertEqual(state.completed, state.total)
            self.assertEqual(len(state.history), 2)
            self.assertIsNotNone(state.validation)
            self.assertEqual(
                [point[0] for point in state.curve], list(range(1, state.total + 1))
            )
            self.assertTrue(state.has_validation)
            self.assertEqual(state.curve[0][1], state.curve[0][2])
            self.assertEqual(state.curve[-1][3], state.validation)
            for _, batch, trend, check in state.curve:
                self.assertEqual(batch is None, trend is None)
                self.assertNotEqual(batch is None, check is None)
            self.assertEqual(
                path.with_suffix(".previous.pth").read_bytes(), b"original"
            )
            self.assertTrue(
                torch.load(path, weights_only=True, map_location="cpu")["qa_mode"]
            )


if __name__ == "__main__":
    unittest.main()
