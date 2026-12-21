"""Один запрос соответствует одной вершине дерева, включая прерванные ответы."""

import asyncio
import contextlib
import json
import time
from types import SimpleNamespace

import httpx

from backend import store
from backend.agents import runtime
from backend.config import DATA, LANG, RequestChat, tr
from backend.core.facts import parse_fact, recall
from backend.providers.registry import stream
from backend.tools import documents, guides, native


def error(exc):
    if isinstance(exc, ExceptionGroup) and len(exc.exceptions) == 1:
        return error(exc.exceptions[0])
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return tr("Истекло время ожидания.", "Request timed out.")
    if isinstance(exc, httpx.HTTPError):
        return tr("Нет связи с моделью.", "Model unavailable.")
    if isinstance(exc, ValueError) and len(str(exc)) < 180:
        return str(exc)
    return type(exc).__name__


def quick(q, cfg, history, docs, nid, mini):
    text = q.casefold().rstrip("?!., ")
    if text.startswith("/find"):
        query = q[5:].strip()
        if not docs or not query:
            return tr(
                "Прикрепите файл и введите /find слово.",
                "Attach a file and enter /find keyword.",
            )
        results = [
            f"**{n} · {line}**\n\n{part}"
            for n, body in docs
            for line, part in native.search_document(body, query)
        ]
        return "\n\n".join(results) or tr("Совпадений нет.", "No matches.")
    expr = native.math_query(q)
    if text.startswith("/calc"):
        expr = native.math_query(q[5:]) or q[5:].strip() or "?"
    if history and not expr:
        expr = guides.follow_up(q, history[-1]["answer"])
    if expr:
        try:
            return native.calculate(expr)
        except ValueError, SyntaxError, ArithmeticError:
            return tr(
                "Проверьте выражение. Пример — /calc 15% от 2400",
                "Check your expression. Try /calc 15% of 2400",
            )
    if cfg.memory:
        with store.connection() as db:
            if fact := parse_fact(q):
                db.execute("INSERT OR REPLACE INTO facts VALUES(?,?,?)", (*fact, nid))
                return tr("Запомнил", "Saved") + " · " + fact[1]
            a = recall(
                q,
                dict(db.execute("SELECT key,value FROM facts")),
                [SimpleNamespace(**n) for n in history],
            )
            if a:
                return a
    if not mini:
        return None

    def norm(x):
        return " ".join(x.casefold().strip().rstrip("?.!").split())

    for lesson in store.lessons():
        if norm(lesson["question"]) == norm(q):
            return lesson["answer"]
    if cfg.smart:
        if text in (
            "привет",
            "приветик",
            "здравствуй",
            "здравствуйте",
            "hello",
            "hi",
            "hey",
            "ку",
        ):
            return tr("Привет! Чем могу помочь?", "Hi! How can I help?")
        if text in (
            "кто ты",
            "как тебя зовут",
            "что ты умеешь",
            "who are you",
            "what can you do",
        ):
            return tr(
                "Я **DUSHESS**. Могу считать, искать в документах, запоминать факты и учиться на ваших исправлениях. Для задач со сложным контекстом выберите подключённую модель.",
                "I’m **DUSHESS**. I can calculate, search documents, remember facts and learn from your corrections. Select a connected model for complex tasks.",
            )
        if text in ("как дела", "how are you"):
            return tr(
                "Готов к работе! Что разберём?",
                "Ready to help! What are we working on?",
            )
        if entry := guides.lookup(q, DATA / "datasets"):
            return entry.answer + "\n\n*" + entry.source + "*"
    return None


async def answer(req, cfg, chat, nid, emit):
    p = next((x for x in cfg.providers if x.id == req.provider), None)
    if p is None:
        raise ValueError(
            tr(
                "Выберите доступную модель в настройках.",
                "Select an available model in settings.",
            )
        )
    history = store.path(chat, req.parent) if cfg.memory else []
    q = req.question.strip()
    docs, images = await asyncio.to_thread(
        documents.context, req.files, q, cfg.rag, req.excluded
    )
    if not req.mentions and (
        (not images and not req.files) or q.startswith(("/find", "/calc"))
    ):
        instant = quick(q, cfg, history, docs, nid, p.kind in ("mini", "local"))
        if instant:
            await emit({"type": "delta", "text": instant})
            return
    system, available = await runtime.prepare(cfg, p, q, req.mentions, emit)
    messages = [
        {"role": role, "content": n[key]}
        for n in history[-16:]
        for role, key in [("user", "question"), ("assistant", "answer")]
    ]
    if docs:
        snippets = []
        for name, body in docs:
            parts = native.search_document(body, q)
            excerpts = (
                "\n".join(x for _, x in parts)
                if len(body) > 6000 and parts
                else body[:6000]
            )
            snippets.append(name + "\n" + excerpts)
        context = "\n\n".join(snippets)[:30000]
        await emit({"type": "source", "name": "RAG", "text": context})
        if p.kind == "mini":
            await emit(
                {
                    "type": "delta",
                    "text": tr("**Фрагменты документов**", "**Document excerpts**")
                    + "\n\n"
                    + context,
                }
            )
            return
        q = "Documents:\n" + context + "\n\nQuestion:\n" + q
    messages.append({"role": "user", "content": q})
    if cfg.auto and available and p.kind != "mini" and not req.mentions:
        messages = await runtime.tool_steps(
            cfg, p, system + runtime.protocol(available), messages, available, emit
        )
    if p.kind == "mini" and req.mentions:
        await emit(
            {
                "type": "delta",
                "text": tr(
                    "Раскройте ход работы выше, чтобы посмотреть результаты. Для обработки инструкций выберите модель с поддержкой системного контекста.",
                    "Expand the activity above to see the results. Select a model with system instruction support to interpret them.",
                ),
            }
        )
        return
    # Учебные примеры не участвуют в выборе функций и не дают доступ к инструментам.
    if p.kind not in ("local", "mini"):
        from backend.training.library import context

        instruction, examples = await asyncio.to_thread(context, p, req.question)
        if instruction:
            system += "\n" + instruction
        if examples:
            messages = examples + messages
            await emit(
                {
                    "type": "source",
                    "name": tr("Учебные примеры", "Training examples"),
                    "text": "\n\n".join(m["content"] for m in examples),
                }
            )
    full = ""
    async for part in stream(p, messages, system, images):
        full += part
        await emit({"type": "delta", "text": part})
    if p.kind == "mini" and cfg.smart and (not full.strip() or guides.fragment(full)):
        await emit(
            {
                "type": "replace",
                "text": tr(
                    "У DUSHESS-AI пока нет связного ответа. Исправьте ответ для обучения или выберите другую модель.",
                    "DUSHESS-AI could not produce a coherent answer. Add a correction or select a different model.",
                ),
            }
        )


async def events(req: RequestChat):
    LANG.set(req.lang)
    cfg = store.settings()
    queue = asyncio.Queue(128)
    chat, nid = store.begin(req)
    result = ""
    # Исключения действуют только для этого хода, в том числе при повторной генерации.
    calls = (
        [{"type": "context", "text": "", "excluded": req.excluded}]
        if req.excluded
        else []
    )
    status = "interrupted"
    last = time.monotonic()

    async def work():
        try:
            async with asyncio.timeout(300):
                await answer(req, cfg, chat, nid, queue.put)
        except Exception as exc:
            await queue.put({"type": "error", "text": error(exc)})
        finally:
            current = asyncio.current_task()
            if current is None or not current.cancelling():
                await queue.put(None)

    task = asyncio.create_task(work())
    try:
        yield encode({"type": "begin", "chat": chat, "id": nid})
        while True:
            try:
                e = await asyncio.wait_for(queue.get(), 10)
            except TimeoutError:
                yield ": ping\n\n"
                continue
            if e is None:
                if status != "failed":
                    status = "done"
                break
            if e["type"] == "delta":
                result += e["text"]
            elif e["type"] == "replace":
                result = e["text"]
            else:
                if (
                    e["type"] == "log"
                    and calls
                    and calls[-1]["type"] == "log"
                    and calls[-1]["name"] == e["name"]
                    and calls[-1].get("call_id") == e.get("call_id")
                ):
                    calls[-1]["text"] += e["text"]
                else:
                    calls.append(e)
                if e["type"] == "error":
                    status = "failed"
            if time.monotonic() - last > 0.8:
                store.save(nid, result, "running", calls)
                last = time.monotonic()
            yield encode(e)
    finally:
        store.save(nid, result, status, calls)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
    if status == "done" and cfg.learn and not req.files and not req.mentions:
        from backend.training.studio import collect_prompt

        collect_prompt(req.question)
    yield encode({"type": "finish", "status": status})


def encode(data):
    return "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"
