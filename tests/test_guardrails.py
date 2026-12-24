"""Границы локального API и интеграций. Без сети и системного хранилища."""

import asyncio
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

from backend import main, store
from backend.agents import mcp_client
from backend.config import Server, defaults
from backend.providers import registry
from backend.training import studio


class Guardrails(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (root / "datasets").mkdir()
        self.enterContext(patch.object(main, "DATA", root))
        self.enterContext(patch.object(studio, "DATA", root))
        self.assertEqual(studio.dataset("fixture.txt").parent, root / "datasets")
        self.enterContext(patch.object(store, "DATA", root))
        self.enterContext(patch.object(store, "DB", root / "test.db"))
        store.init()
        self.vault = self.enterContext(patch.object(main, "secrets", return_value={}))
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                base_url="http://127.0.0.1/api/",
                headers={"x-dushess": "1"},
                transport=httpx.ASGITransport(app=main.app),
            )
        )

    async def test_browser_context(self):
        for site in ("same-site", "cross-site"):
            result = await self.client.get("state", headers={"Sec-Fetch-Site": site})
            self.assertEqual(result.status_code, 403)
            self.assertEqual(result.headers.get("cache-control"), "no-store")
        for site in ("same-origin", "none"):
            result = await self.client.get("state", headers={"Sec-Fetch-Site": site})
            self.assertEqual(result.status_code, 200)
        for key, value in (("host", "localhost"), ("origin", "http://127.0.0.1")):
            request = self.client.build_request(
                "GET", "state", headers=[(key, value), (key, value)]
            )
            self.assertEqual((await self.client.send(request)).status_code, 403)

    async def test_body_limits_before_writing(self):
        async def chunks():
            yield b'{"id":"openai","key":"'
            yield b"a" * (64 * 1024)
            yield b'"}'

        result = await self.client.post(
            "secret", content=chunks(), headers={"Content-Type": "application/json"}
        )
        self.assertEqual(result.status_code, 413)
        self.assertEqual(result.headers.get("cache-control"), "no-store")
        self.vault.assert_not_called()
        path = main.DATA / "datasets"
        result = await self.client.post(
            "file?mode=dataset",
            files=[("file", ("a.txt", b"a")), ("file", ("b.txt", b"b"))],
        )
        self.assertEqual(result.status_code, 400)
        self.assertEqual(list(path.iterdir()), [])

    async def test_ordinary_and_large_routes(self):
        body = b"a" * (8 * 1024**2 + 1)
        result = await self.client.post(
            "actions", content=body, headers={"Content-Type": "application/json"}
        )
        self.assertEqual(result.status_code, 413)
        self.assertEqual(result.headers.get("cache-control"), "no-store")
        result = await self.client.post(
            "file?mode=dataset", files={"file": ("data.txt", body)}
        )
        self.assertEqual(result.status_code, 200)
        self.assertEqual((main.DATA / "datasets/data.txt").read_bytes(), body)

    async def test_endpoint_changed_in_another_tab(self):
        expected = {"kind": "openai", "address": "https://example.invalid/v1"}
        request = {"id": "openai", "expected": expected}
        with patch.object(main, "discover", return_value=[]) as discover:
            result = await self.client.post("models", json=request)
            self.assertEqual(result.status_code, 409)
            discover.assert_not_awaited()
        result = await self.client.post("secret", json=request | {"key": "test-key"})
        self.assertEqual(result.status_code, 409)
        self.vault.assert_not_called()
        cfg = defaults()
        provider = next(p for p in cfg.providers if p.id == "openai")
        provider.url = expected["address"]
        await main.settings(cfg)
        result = await self.client.post("secret", json=request | {"key": "test-key"})
        self.assertEqual(result.status_code, 200)
        self.vault.assert_called_once_with(provider, {"key": "test-key", "headers": {}})
        self.assertEqual((await self.client.get("state")).json()["keys"], ["openai"])
        await main.settings(defaults())
        self.assertEqual((await self.client.get("state")).json()["keys"], [])

    async def test_rejected_headers_do_not_reach_vault(self):
        for data in (
            {"key": ["test-key"]},
            {"key": "test-key\n"},
            {"headers": {"Host": "test-key"}},
            {"headers": {"x-trace": "test-key\r"}},
            {"headers": {"x-test": "test-key", "X-Test": "other"}},
            {"headers": {"content-length": "42"}},
        ):
            with self.subTest(data=data):
                result = await self.client.post("secret", json={"id": "openai"} | data)
                self.assertEqual(result.status_code, 400)
                self.assertNotIn("test-key", result.text)
        self.vault.assert_not_called()

    async def test_provider_badges_are_bound_to_saved_addresses(self):
        store.put("keys", ["openai"])
        cfg = defaults()
        original = next(p for p in cfg.providers if p.id == "openai")
        self.assertEqual(main.provider_keys(cfg), {registry.secret_id(original)})
        other = cfg.model_copy(deep=True)
        next(p for p in other.providers if p.id == "openai").url = "https://example.invalid"
        await main.settings(other)
        self.assertEqual((await self.client.get("state")).json()["keys"], [])
        await main.settings(cfg)
        self.assertEqual((await self.client.get("state")).json()["keys"], ["openai"])
        await main.set_secret({"id": "openai", "key": "", "headers": {}})
        self.assertEqual((await self.client.get("state")).json()["keys"], [])

    def test_vault_errors_hide_values(self):
        p = next(item for item in defaults().providers if item.id == "openai")
        with (
            patch("keyring.set_password", side_effect=ValueError("test-key")),
            self.assertRaises(ValueError) as fail,
        ):
            registry.secrets(p, {"key": "test-key", "headers": {}})
        self.assertNotIn("test-key", str(fail.exception))
        with (
            patch("keyring.get_password", return_value='{"headers":{"Host":"example.invalid"}}'),
            self.assertRaises(ValueError),
        ):
            registry.headers(p)

    async def test_mcp_destination(self):
        cfg = defaults()
        server = Server(
            id="demo", kind="stdio", address="python", args=["demo.py"], enabled=True
        )
        cfg.servers = [server]
        await main.settings(cfg)
        expected = {"kind": "stdio", "address": "python", "args": ["other.py"]}
        request = {"expected": expected, "id": "demo", "server": True}
        with patch.object(
            main.mcp_client, "connect", return_value=SimpleNamespace(info={})
        ) as connect:
            result = await self.client.post("mcp", json=request)
            self.assertEqual(result.status_code, 409)
            connect.assert_not_awaited()
        result = await self.client.post("secret", json=request)
        self.assertEqual(result.status_code, 409)
        self.vault.assert_not_called()
        other = server.model_copy(update={"args": ["other.py"]})
        self.assertNotEqual(registry.secret_id(server), registry.secret_id(other))
        expected["args"] = server.args
        result = await self.client.post(
            "secret", json=request | {"headers": {"A": "Б"}}
        )
        self.assertEqual(result.status_code, 200)
        self.vault.assert_called_once()
        cfg.servers = [
            Server(
                id="demo", kind="sse", address="http://example.invalid", enabled=True
            )
        ]
        with self.assertRaises(ValueError):
            await main.settings(cfg)
        self.assertEqual(store.settings().servers, [server])

    async def test_mcp_connection_cleanup(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def running():
            started.set()
            await finish.wait()

        old = SimpleNamespace(task=asyncio.create_task(running()), stop=asyncio.Event())
        await started.wait()
        with patch.object(mcp_client, "clients", {"demo": old}):
            closing = asyncio.create_task(mcp_client.close())
            await asyncio.wait_for(old.stop.wait(), 1)
            newer = object()
            mcp_client.clients["demo"] = newer
            finish.set()
            await closing
            self.assertTrue(old.task.done())
            self.assertIs(mcp_client.clients["demo"], newer)

    def test_provider_urls(self):
        p = next(item for item in defaults().providers if item.id == "custom")
        for url in ("http://127.0.0.1:8000", "http://[::1]", "https://example.invalid"):
            p.url = url + "/"
            self.assertEqual(registry.base(p), url)
        for url in (
            "http://example.invalid",
            "https://:demo@example.invalid",
            "https://example.invalid:70000",
            "https://example.invalid/\n",
        ):
            p.url = url
            with self.subTest(url=url), self.assertRaises(ValueError):
                registry.base(p)

    def test_mask_across_log_reads(self):
        text = "a" * 1020 + "test-key\n" + "b" * 5000 + "\nnext\n"
        stream = io.StringIO(text)
        lines = list(mcp_client.masked_lines(stream, {"demo": "test-key"}))
        self.assertNotIn("test-key", "".join(lines))
        self.assertIn("***", lines[0])
        self.assertLess(len("".join(lines)), 2000)
        self.assertEqual(lines[-1], "next\n")

    def test_existing_keyring_name(self):
        p = next(item for item in defaults().providers if item.id == "custom")
        p.url = "https://example.invalid"
        name = hashlib.sha256(f"Provider:{p.id}@{p.url}".encode()).hexdigest()
        self.assertEqual(registry.secret_id(p), name)
