"""Соединение принадлежит одной задаче, в том числе при отмене."""

import asyncio
import codecs
import os
import threading
from collections import deque
from contextlib import AsyncExitStack

from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamablehttp_client

from backend.providers.registry import secrets
from mcp import ClientSession, StdioServerParameters


class Client:
    def __init__(self, s):
        self.s = s
        self.ready = asyncio.Event()
        self.stop = asyncio.Event()
        self.error = None
        self.session = None
        self.info = {}
        self.log = deque(maxlen=150)
        self.task = asyncio.create_task(self.run())

    async def run(self):
        s = self.s
        try:
            cfg = secrets(s)
            async with AsyncExitStack() as stack:
                if s.kind == "stdio":
                    rd, wr = os.pipe()
                    err = stack.enter_context(os.fdopen(wr, "w", encoding="utf-8"))

                    def read_log():
                        decode = codecs.getincrementaldecoder("utf8")("replace")
                        with os.fdopen(rd, "rb", buffering=0) as f:
                            while block := f.read(1024):
                                text = decode.decode(block)
                                for v in cfg.get("headers", {}).values():
                                    if v:
                                        text = text.replace(v, "***")
                                self.log.append(text)

                    threading.Thread(target=read_log, daemon=True).start()
                    transport = stdio_client(
                        StdioServerParameters(
                            command=s.address, args=s.args, env=cfg.get("headers", {})
                        ),
                        errlog=err,
                    )
                else:
                    transport = (
                        sse_client if s.kind == "sse" else streamablehttp_client
                    )(s.address, headers=cfg.get("headers", {}))
                reader, writer, *_ = await stack.enter_async_context(transport)
                api = await stack.enter_async_context(ClientSession(reader, writer))
                self.session = api
                async with asyncio.timeout(25):
                    init = await api.initialize()
                    for name in ("tools", "resources", "prompts"):
                        self.info[name] = []
                        if getattr(init.capabilities, name, None):
                            page = await getattr(api, "list_" + name)()
                            self.info[name] = [
                                x.model_dump(mode="json") for x in getattr(page, name)
                            ]
                self.ready.set()
                while not self.stop.is_set():
                    try:
                        await asyncio.wait_for(self.stop.wait(), 15)
                    except TimeoutError:
                        await asyncio.wait_for(api.send_ping(), 6)
        except Exception as exc:
            self.error = type(exc).__name__
        finally:
            self.ready.set()
            self.session = None


clients = {}


async def connect(s):
    if not s.enabled:
        raise ValueError("MCP disabled")
    c = clients.get(s.id)
    if not c or c.task.done() or c.s != s:
        if c:
            c.stop.set()
        c = clients[s.id] = Client(s)
    await asyncio.wait_for(c.ready.wait(), 30)
    if not c.session:
        raise ValueError(c.error or "MCP offline")
    return c


async def close():
    for c in clients.values():
        c.stop.set()
    if clients:
        tasks = [c.task for c in clients.values()]
        _, pending = await asyncio.wait(tasks, timeout=4)
        for t in pending:
            t.cancel()
    clients.clear()
