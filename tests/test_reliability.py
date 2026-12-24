"""Проверки чистой установки, импорта и восстановления после сбоев записи."""

import asyncio
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from backend import main, store
from backend.agents import runtime
from backend.config import defaults
from backend.core import chat
from backend.providers import local, mini, registry
from backend.training import studio


class Launcher(unittest.TestCase):
    def test_isolated_launch_hints(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        script = root / "Chat.py"
        script.write_bytes(
            (Path(__file__).resolve().parents[1] / "Chat.py").read_bytes()
        )

        def run(*args):
            return subprocess.run(
                [sys.executable, "-I", "-S", "-X", "utf8", str(script), *args],
                capture_output=True,
                timeout=10,
                encoding="utf-8",
            )

        self.assertIn("8501", run("--help").stdout)
        for value in ("-1", "65536"):
            result = run("--port", value)
            self.assertEqual(result.returncode, 2)
            self.assertIn("65535", result.stderr)
        self.assertIn("npm ci", run().stderr)
        frontend = root / "frontend/dist"
        frontend.mkdir(parents=True)
        (frontend / "index.html").touch()
        self.assertIn("pip install", run().stderr)


class Reliability(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "datasets").mkdir()
        (root / "models").mkdir()
        for module in (main, store, chat, studio):
            self.enterContext(patch.object(module, "DATA", root))
        for module in (main, mini, registry, studio):
            self.enterContext(patch.object(module, "MODEL", root / "models/mini.pth"))
        self.enterContext(
            patch.object(local, "folder", root / "models/Qwen2.5-0.5B-Instruct")
        )
        self.enterContext(patch.object(store, "DB", root / "test.sqlite3"))
        self.enterContext(patch.object(studio, "state", dict(phase="idle", log=[])))
        self.enterContext(patch.object(studio, "task", None))
        store.init()
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                base_url="http://127.0.0.1/api/",
                headers={"x-dushess": "1"},
                transport=httpx.ASGITransport(app=main.app),
            )
        )

    async def ask(self, question, provider="mini"):
        response = await self.client.post(
            "chat",
            json=dict(
                request_id=f"request-{len(store.chats())}",
                question=question,
                provider=provider,
            ),
        )
        self.assertEqual(response.status_code, 200)
        return [
            json.loads(x[6:])
            for x in response.text.splitlines()
            if x.startswith("data: ")
        ]

    async def test_local_request_policy(self):
        for headers, status in (
            ({"origin": ""}, 403),
            ({"origin": "https://example.org"}, 403),
            ({"content-length": "-1"}, 400),
            ({"content-length": "270000001"}, 413),
        ):
            response = await self.client.get("state", headers=headers)
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            self.assertEqual(response.headers.get("x-content-type-options"), "nosniff")
        response = await self.client.get("state")
        self.assertIn("form-action 'self'", response.headers["content-security-policy"])
        self.assertEqual(response.headers["cross-origin-opener-policy"], "same-origin")
        self.assertIn("microphone=()", response.headers["permissions-policy"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cross-origin-resource-policy"], "same-origin")
        self.assertEqual(response.headers["referrer-policy"], "no-referrer")
        self.assertEqual(response.headers["x-frame-options"], "DENY")

    async def test_no_weights(self):
        self.assertEqual((await self.ask("/calc 8*7"))[1]["text"], "56")
        for model, label in [("mini", "DUSHESS-AI"), ("local", "Qwen")]:
            with self.subTest(model=model):
                result = await self.client.post("models", json={"id": model})
                self.assertEqual(result.json(), [])
                load = await self.client.post(
                    "models", json={"id": model, "load": True}
                )
                self.assertEqual(load.status_code, 400)
                self.assertIn(label, load.json()["error"])
                response = await self.ask("Расскажи о фотосинтезе", model)
                self.assertEqual(response[-1]["status"], "failed")
                self.assertIn(label, response[-2]["text"])
        for name in ("weights", "absent.jsonl"):
            result = await self.client.get("download", params={"name": name})
            self.assertEqual(result.status_code, 404)

    async def test_partial_model_before_teacher_call(self):
        local.folder.mkdir()
        (local.folder / "model.safetensors").write_bytes(b"partial")
        self.assertFalse((await self.client.get("state")).json()["local"])
        cfg = defaults()
        next(p for p in cfg.providers if p.id == "lite").model = "Teacher"
        store.put("settings", cfg.model_dump())
        with patch.object(studio, "collect") as ask:
            studio.start(
                studio.Job(
                    source="coach", teacher="lite", student="local", query="Тест"
                )
            )
            await studio.task
            ask.assert_not_awaited()
        self.assertEqual(studio.state["phase"], "failed")
        self.assertIn("Qwen", studio.state["error"])

    async def test_broken_guide_does_not_block_chat(self):
        guide = studio.dataset("russian.jsonl")
        guide.write_bytes(
            b'bad JSON\n\xff\n{"instruction":"curious otter","output":"ok"}\n'
        )
        with self.assertLogs("backend.tools.guides", "WARNING"):
            result = await self.ask("curious otter")
        self.assertIn("ok", result[1]["text"])
        self.assertEqual(result[-1]["status"], "done")

    async def test_import_status_and_rollback(self):
        rows = [
            dict(question="q", answer="a", status=status)
            for status in ("done", "failed", "interrupted", "running")
        ]
        cid = store.restore(rows)
        tree = store.tree(cid)
        self.assertEqual(
            [x["status"] for x in tree],
            ["done", "failed", "interrupted", "interrupted"],
        )
        self.assertEqual(len(store.path(cid, tree[-1]["id"])), 1)
        for bad in (
            [None],
            rows + [{"id": []}],
            rows + [rows[0] | {"parent": 8}],
            True,
        ):
            with self.subTest(rows=bad):
                result = await self.client.post("import", json={"rows": bad})
                self.assertEqual(result.status_code, 400)
        self.assertEqual([x["id"] for x in store.chats()], [cid])
        self.assertEqual(store.tree(cid), tree)

    async def test_long_history_delete_and_clear(self):
        rows = [dict(question="long", answer="reply")] * 1100
        keep = store.restore([dict(question="keep", answer="reply")])
        cid = store.restore(rows)
        await main.actions({"op": "delete", "id": cid})
        self.assertFalse(store.chats("long"))
        self.assertEqual(store.chats("keep")[0]["id"], keep)
        store.restore(rows)
        await main.actions({"op": "clear"})
        self.assertFalse(store.chats())
        with store.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM search").fetchone()[0], 0)

    async def test_dataset_failure_and_retry(self):
        path = studio.dataset("upload.txt")

        def partial(source, target):
            target.write(b"half")
            self.assertFalse(path.exists())
            raise OSError("no space")

        async def send(body):
            return await self.client.post(
                "file?mode=dataset", files={"file": (path.name, body)}
            )

        with patch.object(main.shutil, "copyfileobj", partial):
            self.assertEqual((await send(b"initial")).status_code, 400)
        self.assertEqual((await send(b"")).status_code, 400)
        self.assertFalse(list(path.parent.iterdir()))
        self.assertEqual((await send(b"retry")).status_code, 200)
        self.assertEqual((await send(b"duplicate")).status_code, 400)
        self.assertEqual(path.read_bytes(), b"retry")
        self.assertEqual(list(path.parent.iterdir()), [path])

    async def test_simultaneous_uploads(self):
        path = studio.dataset("shared.txt")
        bodies = [b"a" * 10000, b"b" * 10000]
        replies = await asyncio.gather(
            *(
                self.client.post("file?mode=dataset", files={"file": (path.name, data)})
                for data in bodies
            )
        )
        self.assertCountEqual([r.status_code for r in replies], [200, 400])
        winner = next(i for i, r in enumerate(replies) if r.status_code == 200)
        self.assertEqual(path.read_bytes(), bodies[winner])
        self.assertEqual(list(path.parent.iterdir()), [path])

    async def test_rules_replacement_preserves_original_on_failure(self):
        path = main.DATA / "example.md"
        path.write_text("before", encoding="utf-8")
        with patch.dict(runtime.RULES, {"global": path}):
            request = {"scope": "global", "text": "after"}
            with patch("backend.files.os.fsync", side_effect=OSError("no space")):
                self.assertEqual(
                    (await self.client.post("rules", json=request)).status_code, 400
                )
            self.assertEqual(path.read_text(encoding="utf-8"), "before")
            self.assertEqual(
                (await self.client.post("rules", json=request)).status_code, 200
            )
        self.assertEqual(path.read_text(encoding="utf-8"), "after")
