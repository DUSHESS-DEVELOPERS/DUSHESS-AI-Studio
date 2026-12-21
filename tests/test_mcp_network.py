"""Проверка сетевых транспортов MCP без внешних сервисов."""

import asyncio
import json
import socket
import unittest
from typing import Literal
from unittest.mock import patch

import uvicorn
from mcp.server.fastmcp import FastMCP

from backend.agents import mcp_client, runtime
from backend.config import Server, defaults


class NetworkMCP(unittest.IsolatedAsyncioTestCase):
    async def test_transports(self):
        for kind in ("http", "sse"):
            with self.subTest(kind=kind):
                await self.run_transport(kind)

    async def run_transport(self, kind: Literal["http", "sse"]):
        mcp = FastMCP("Локальная проверка", host="127.0.0.1", log_level="WARNING")

        @mcp.tool()
        def add(a: int, b: int) -> int:
            return a + b

        @mcp.resource("test://reference")
        def reference() -> str:
            return "Проверка ресурсов"

        @mcp.prompt()
        def question() -> str:
            return "Сколько будет два плюс два?"

        app = mcp.sse_app() if kind == "sse" else mcp.streamable_http_app()
        server = uvicorn.Server(
            uvicorn.Config(
                app, log_config=None, access_log=False, timeout_graceful_shutdown=3
            )
        )
        with socket.socket() as sock, patch.object(mcp_client, "secrets", lambda s: {}):
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            path = "sse" if kind == "sse" else "mcp"
            cfg = defaults()
            cfg.servers = [
                Server(
                    id="test",
                    kind=kind,
                    address=f"http://127.0.0.1:{port}/{path}",
                    enabled=True,
                    allowed=["add"],
                )
            ]
            task = asyncio.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(30):
                    while not server.started:
                        if task.done():
                            await task
                            self.fail("Сервер завершился до запуска")
                        await asyncio.sleep(0.02)
                    client = await mcp_client.connect(cfg.servers[0])
                    self.assertTrue(client.info["prompts"])
                    self.assertTrue(client.info["resources"])
                    self.assertIn("test:add", await runtime.tools(cfg))
                    result = json.loads(
                        await runtime.call(cfg, "test:add", {"a": 3, "b": 4}, None)
                    )
                    self.assertEqual(result["content"][0]["text"], "7")
                    self.assertIs(client, await mcp_client.connect(cfg.servers[0]))
                    cfg.servers[0].allowed = []
                    with self.assertRaises(ValueError):
                        await runtime.call(cfg, "test:add", {"a": 3, "b": 4}, None)
            finally:
                await mcp_client.close()
                server.should_exit = True
                await asyncio.wait_for(task, 8)
            self.assertFalse(mcp_client.clients)
