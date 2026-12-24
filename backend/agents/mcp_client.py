"""Соединение принадлежит одной задаче, в том числе при отмене."""

import asyncio
import os
import threading
from collections import deque
from contextlib import AsyncExitStack

import httpx
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from backend.providers.registry import secrets, validate_endpoint
from mcp import ClientSession, StdioServerParameters


def masked_lines(stream, env):
    # Маскируем целую строку до помещения в очередь. Секрет может пересечь
    # границу чтений из канала. Слишком длинную строку пропускаем целиком.
    values = {v for item in env.values() for v in item.splitlines() if v}
    masks = sorted(values, key=len, reverse=True)
    while line := stream.readline(4097):
        if len(line) > 4096:
            while line and not line.endswith("\n"):
                line = stream.readline(4097)
            yield "[…]\n"
            continue
        for value in masks:
            line = line.replace(value, "***")
        yield line


def http_client(headers=None, timeout=None, auth=None):
    return httpx.AsyncClient(
        headers=headers,
        timeout=timeout or httpx.Timeout(30, read=300),
        auth=auth,
        trust_env=False,
    )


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
            cfg = await asyncio.to_thread(secrets, s)
            headers = cfg.get("headers", {})
            async with AsyncExitStack() as stack:
                if s.kind == "stdio":
                    rd, wr = os.pipe()
                    err = stack.enter_context(os.fdopen(wr, "w", encoding="utf-8"))

                    def read_log():
                        with os.fdopen(rd, encoding="utf-8", errors="replace") as f:
                            self.log.extend(masked_lines(f, headers))

                    threading.Thread(target=read_log, daemon=True).start()
                    transport = stdio_client(
                        StdioServerParameters(
                            command=s.address, args=s.args, env=headers
                        ),
                        errlog=err,
                    )
                elif s.kind == "sse":
                    transport = sse_client(
                        s.address, headers=headers, httpx_client_factory=http_client
                    )
                else:
                    http = await stack.enter_async_context(http_client(headers))
                    transport = streamable_http_client(s.address, http_client=http)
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
    if s.kind != "stdio":
        validate_endpoint(s.address, mcp=True)
    c = clients.get(s.id)
    if not c or c.task.done() or c.s != s:
        if c:
            c.stop.set()
        c = clients[s.id] = Client(s)
    try:
        await asyncio.wait_for(c.ready.wait(), 30)
    except TimeoutError:
        if clients.get(s.id) is c:
            del clients[s.id]
        c.stop.set()
        c.task.cancel()
        await asyncio.gather(c.task, return_exceptions=True)
        raise ValueError("MCP timeout") from None
    if not c.session or c.stop.is_set() or clients.get(s.id) is not c:
        raise ValueError(c.error or "MCP offline")
    return c


async def close():
    closing = list(clients.values())
    clients.clear()
    for c in closing:
        c.stop.set()
    if closing:
        tasks = [c.task for c in closing]
        _, pending = await asyncio.wait(tasks, timeout=4)
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
