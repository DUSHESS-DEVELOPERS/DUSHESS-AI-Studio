"""Локальные проверки без изменения истории пользователя."""

import asyncio
import json
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import httpx

from backend import store
from backend.agents import mcp_client, runtime
from backend.config import RequestChat, defaults
from backend.core.chat import events
from backend.providers import registry
from backend.tools import documents, guides, native
from backend.training import studio


class System(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for obj, name, val in [
            (store, "DB", Path(self.tmp.name) / "test.db"),
            (store, "DATA", Path(self.tmp.name)),
            (studio, "DATA", Path(self.tmp.name)),
        ]:
            change = patch.object(obj, name, val)
            change.start()
            self.addCleanup(change.stop)
        (Path(self.tmp.name) / "datasets").mkdir()
        store.init()

    async def ask(self, text, **kw):
        req = RequestChat(question=text, request_id=uuid.uuid4().hex, **kw)
        output = [json.loads(line[6:]) async for line in events(req)]
        self.assertEqual(output[-1]["status"], "done", output)
        return store.tree(output[0]["chat"])[-1]

    def test_builtin_model_label(self):
        cfg = defaults()
        model = next(p for p in cfg.providers if p.id == "mini")
        self.assertEqual((model.name, model.model), ("DUSHESS-AI", "DUSHESS-AI"))
        model.name, model.model, model.temp = "DUSHESS MiniGPT", "MiniGPT", 0.21
        store.put("settings", cfg.model_dump())
        loaded = next(p for p in store.settings().providers if p.id == "mini")
        self.assertEqual(
            (loaded.name, loaded.model, loaded.temp), ("DUSHESS-AI", "DUSHESS-AI", 0.21)
        )

    async def test_history(self):
        first = await self.ask("15% от 2400")
        self.assertEqual(first["answer"], "360")
        a = await self.ask("умножь на 2", parent=first["id"], chat=first["chat"])
        b = await self.ask("прибавь 4", parent=first["id"], chat=first["chat"])
        self.assertEqual((a["answer"], b["answer"]), ("720", "364"))
        self.assertEqual(len(store.path(first["chat"], b["id"])), 2)
        self.assertEqual(len(store.chats("УМНОЖ")), 1)
        imported = store.restore(store.tree(a["chat"]))
        self.assertEqual(len(store.tree(imported)), 3)
        with self.assertRaises(ValueError):
            store.restore([{"id": 2, "parent": 3, "question": "x", "answer": "a"}])
        self.assertEqual(len(store.chats()), 2)

    async def test_facts(self):
        await self.ask("Меня зовут Ира")
        self.assertIn("Ира", (await self.ask("Как меня зовут?"))["answer"])
        row = await self.ask("привет")
        with store.connection() as c:
            c.execute(
                "UPDATE nodes SET vote=1, correction='Проверено' WHERE id=?",
                (row["id"],),
            )
        self.assertEqual((await self.ask("Привет!"))["answer"], "Проверено")
        cfg = defaults()
        cfg.memory = False
        store.put("settings", cfg.model_dump())
        self.assertNotIn("Ира", (await self.ask("привет"))["answer"])

    async def test_documents(self):
        data = documents.upload("d.txt", "Кодовое слово ВИШНЯ".encode(), True)
        self.assertIn(
            "ВИШНЯ", (await self.ask("/find вишня", files=[data["id"]]))["answer"]
        )
        self.assertTrue(documents.context([], "вишня", True)[0])
        with self.assertRaises(ValueError):
            studio.dataset("../file.json")

    async def test_source_pills(self):
        chosen = documents.upload("one.txt", "Метод КАШТАН один".encode(), True)
        other = documents.upload("two.txt", "Метод КАШТАН два".encode(), True)
        cfg = defaults()
        cfg.rag = True
        store.put("settings", cfg.model_dump())
        result = await self.ask("/find КАШТАН", excluded=[chosen["id"]])
        self.assertIn("two.txt", result["answer"])
        self.assertNotIn("one.txt", result["answer"])
        self.assertEqual(result["events"][0]["excluded"], [chosen["id"]])
        self.assertFalse(
            documents.context([], "КАШТАН", True, [chosen["id"], other["id"]])[0]
        )
        self.assertEqual(len(documents.context([], "КАШТАН", True)[0]), 2)
        self.assertTrue(
            documents.context([chosen["id"]], "КАШТАН", False, [chosen["id"]])[0]
        )

    def test_guides(self):
        path = Path(__file__).resolve().parent / "fixtures"
        for q, n in [
            ("Как проверить безударную гласную?", 1),
            ("ПРЕ и ПРИ", 10),
            ("Past Simple vs Present Perfect", 2),
        ]:
            result = guides.lookup(q, path)
            assert result is not None
            self.assertTrue(result.source.endswith("· " + str(n)))
        for q in [
            "Что такое Python?",
            "слова",
            "/find past simple",
            "корни с чередованием",
        ]:
            self.assertIsNone(guides.lookup(q, path))

    def test_fragments(self):
        for s in (" в или с Ах и ( и ", "Чтобы и в 1. ", "Чтобы ", "текст " * 7, "..."):
            self.assertTrue(guides.fragment(s))
        for s in ("Привет!", "Да.", "42", "Это простой пример."):
            self.assertFalse(guides.fragment(s))

    def test_calc(self):
        self.assertEqual(native.calculate("9007199254740993-9007199254740992"), "1")
        self.assertIsNone(native.math_query("2026-03-05"))
        self.assertIsNone(guides.follow_up("прибавь 4", "ошибка"))

    async def test_streams(self):
        real = httpx.AsyncClient

        def client(**kw):
            return real(
                transport=httpx.MockTransport(
                    lambda req: httpx.Response(200, text=wire)
                ),
                **kw,
            )

        with (
            patch.object(httpx, "AsyncClient", client),
            patch.object(registry, "secrets", lambda p: {}),
        ):
            p = None
            msgs = [{"role": "user", "content": "Hi"}]
            for p in defaults().providers:
                if p.kind in ("mini", "local"):
                    continue
                p.url = "https://example.org"
                p.model = "demo"
                wire = {
                    "ollama": '{"message":{"content":"hi"},"done":true}',
                    "anthropic": 'data: {"delta":{"text":"hi"}}\n\ndata: {"type":"message_stop"}\n\n',
                    "gemini": 'data: {"candidates":[{"content":{"parts":[{"text":"hi"}]},"finishReason":"STOP"}]}\n\n',
                }.get(
                    p.kind,
                    'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n\n',
                )
                self.assertEqual(await registry.collect(p, msgs), "hi")
            assert p is not None
            wire = 'data: {"choices":[{"delta":{"content":"part"}}]}\n\n'
            with self.assertRaises(ValueError):
                await registry.collect(p, msgs)

    async def test_distill(self):
        cfg = defaults()
        t = next(p for p in cfg.providers if p.id == "openai")
        t.model = "teacher"
        store.put("settings", cfg.model_dump())
        studio.state.update(log=[])
        with (
            patch.object(registry, "secrets", lambda p: {}),
            patch.object(
                studio,
                "collect",
                side_effect=[
                    '{"question":"Q","answer":"A"}',
                    "B",
                    '{"score":20,"critique":"C","answer":"A"}',
                ],
            ),
        ):
            await studio.distill(
                studio.Job(source="distill", teacher=t.id, count=1, query="test")
            )
            row = json.loads(studio.dataset(studio.state["file"]).read_text("utf8"))
            self.assertEqual((row["answer"], row["score"]), ("A", 20))

    async def test_partial_distillation(self):
        # Ошибка формата не должна терять следующий пример или увеличивать число вызовов.
        studio.state.update(log=[])
        task = studio.Job(source="distill", teacher="local", count=2, query="Сложение")
        responses = [
            '{"question":"1+1","answer":"2"}',
            "2",
            "SCORE: 100\nCRITIQUE: Нет обязательного поля ответа.",
            '{"question":"2+2","answer":"4"}',
            "5",
            'SCORE: 0\nANSWER: 4\nCRITIQUE: Получено "5".',
        ]
        with patch.object(studio, "collect", side_effect=responses) as generate:
            await studio.distill(task)
        self.assertEqual(generate.await_count, 6)
        self.assertEqual(studio.state["completed"], 1)
        row = json.loads(studio.dataset(studio.state["file"]).read_text("utf8"))
        self.assertEqual(
            (row["question"], row["score"], row["answer"]), ("2+2", 0, "4")
        )

    async def test_python_tool(self):
        chunks = []

        async def emit(evt):
            chunks.append(evt["text"])

        text = await runtime.python_run(
            "example.word_count", {"text": "Раз два три"}, emit
        )
        self.assertIn("\x1b[36m", text)
        self.assertEqual(text.strip().splitlines()[-1], "3")
        self.assertEqual("".join(chunks), text)

    async def test_parallel_tools(self):
        emitted = []

        async def emit(evt):
            emitted.append(evt)

        cfg = defaults()
        cfg.plugins = ["example.word_count"]
        await asyncio.gather(
            *(
                runtime.run_tool(
                    cfg, "example.word_count", json.dumps({"text": words}), emit
                )
                for words in ["Один", "Два слова"]
            )
        )
        ids = {e["call_id"] for e in emitted}
        self.assertEqual(len(ids), 2)
        for key in ids:
            group = [e for e in emitted if e["call_id"] == key]
            self.assertEqual(group[0]["type"], "start")
            self.assertEqual(group[-1]["type"], "tool")
            words = json.loads(group[0]["text"])["text"].split()
            output = group[-1]["text"]
            self.assertEqual(output.strip().splitlines()[-1], str(len(words)))
            self.assertEqual(
                "".join(e["text"] for e in group if e["type"] == "log"), output
            )

    async def test_native_function(self):
        from backend.agents.functions import choose

        p = next(x for x in defaults().providers if x.id == "openai")
        real = httpx.AsyncClient

        def respond(req):
            fn = json.loads(req.content)["tools"][0]["function"]["name"]
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {"function": {"name": fn, "arguments": '{"x":3}'}}
                                ]
                            }
                        }
                    ]
                },
            )

        with (
            patch.object(
                httpx,
                "AsyncClient",
                lambda **kw: real(transport=httpx.MockTransport(respond), **kw),
            ),
            patch.object(registry, "secrets", lambda p: {}),
        ):
            actual = await choose(
                p,
                [{"role": "user", "content": "square"}],
                "",
                {"calc:square": {"description": "test", "schema": {"type": "object"}}},
            )
            self.assertEqual(actual, {"tool": "calc:square", "args": {"x": 3}})

    async def test_cancel_stream(self):
        req = RequestChat(question="Привет", request_id=uuid.uuid4().hex)
        gen = events(req)
        first = json.loads((await anext(gen))[6:])
        await gen.aclose()
        self.assertEqual(store.tree(first["chat"])[0]["status"], "interrupted")
        with self.assertRaises(ValueError):
            store.begin(req)

    async def test_mcp(self):
        from backend.config import Server

        server = Path(self.tmp.name) / "demo.py"
        server.write_text(
            "from mcp.server.fastmcp import FastMCP\nm=FastMCP('test')\n@m.tool()\ndef square(x:int)->int:return x*x\nm.run()",
            encoding="utf8",
        )
        cfg = defaults()
        cfg.servers = [
            Server(
                id="test",
                kind="stdio",
                address=sys.executable,
                args=[str(server)],
                enabled=True,
                allowed=["square"],
            )
        ]
        try:
            with patch.object(mcp_client, "secrets", lambda s: {}):
                self.assertIn("test:square", await runtime.tools(cfg))
                self.assertIn(
                    "49", await runtime.call(cfg, "test:square", {"x": 7}, None)
                )
        finally:
            await mcp_client.close()
