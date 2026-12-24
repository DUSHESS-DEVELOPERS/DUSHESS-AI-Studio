"""Потоковые адаптеры. Секреты привязаны к адресу подключения."""

import asyncio
import hashlib
import json
import re
from urllib.parse import quote, urlsplit

import httpx

from backend.config import MODEL, Provider, Server, tr

from . import mini


def secret_id(p: Provider | Server):
    address = p.address if isinstance(p, Server) else p.url
    # Сохраняем имена HTTP-записей. У stdio один интерпретатор может запускать
    # разные программы, поэтому старым записям без привязки к аргументам не доверяем.
    if isinstance(p, Server) and p.kind == "stdio":
        identity = "stdio:" + json.dumps([p.id, address, p.args])
    else:
        identity = f"{type(p).__name__}:{p.id}@{address}"
    return hashlib.sha256(identity.encode()).hexdigest()


def validate_credentials(p, key, headers):
    if not isinstance(key, str) or (key and isinstance(p, Server)):
        raise ValueError("API key")
    if not isinstance(headers, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in headers.items()
    ):
        raise ValueError("headers")
    if p.kind == "stdio":
        if any(not k or "=" in k or "\0" in k + v for k, v in headers.items()):
            raise ValueError("MCP env")
        return
    names = {k.lower() for k in headers}
    reserved = {"host", "content-length", "transfer-encoding", "connection", "upgrade"}
    if (
        len(names) != len(headers)
        or names & reserved
        or any(
            k.startswith("proxy-") or not re.fullmatch(r"[a-z0-9!#$%&'*+.^_~|-]+", k)
            for k in names
        )
        or any(
            not re.fullmatch(r"[ -~]*", v) or v != v.strip()
            for v in [key, *headers.values()]
        )
    ):
        raise ValueError(
            tr("Проверьте ключ и HTTP-заголовки.", "Check key and HTTP headers.")
        )


def secrets(p, value=None):
    import keyring
    from keyring.errors import KeyringError

    name = secret_id(p)
    try:
        if value is not None:
            keyring.set_password("DUSHESS", name, json.dumps(value))
            return value
        cfg = json.loads(keyring.get_password("DUSHESS", name) or "{}")
    except KeyringError, OSError, ValueError, RuntimeError:
        raise ValueError(
            tr("Ошибка хранилища секретов ОС.", "OS credential store error.")
        ) from None
    if not isinstance(cfg, dict):
        raise ValueError("keyring")
    validate_credentials(p, cfg.get("key", ""), cfg.get("headers", {}))
    return cfg


def validate_endpoint(url: str, *, mcp=False):
    try:
        u = urlsplit(url)
        port = u.port
        target = httpx.URL(url)
    except httpx.InvalidURL, ValueError:
        raise ValueError("URL") from None
    if (
        not u.hostname
        or u.username is not None
        or u.password is not None
        or port == 0
        or (not mcp and "?" in url)
        or "#" in url
        or "\\" in url
        or re.search(r"[\x00-\x20\x7f]", url)
        or u.scheme not in ("http", "https")
        or target.scheme != u.scheme
        or not target.host
    ):
        raise ValueError("URL")
    local = {"localhost", "127.0.0.1", "::1"}
    if u.scheme == "http" and (u.hostname not in local or target.host not in local):
        raise ValueError(
            tr("Для удалённого адреса нужен HTTPS.", "Remote URLs require HTTPS.")
        )


def base(p):
    url = p.url.rstrip("/")
    validate_endpoint(url)
    return url


def headers(p):
    cfg = secrets(p)
    h = {"Content-Type": "application/json"}
    if p.kind == "anthropic":
        h["anthropic-version"] = "2023-06-01"
    if key := cfg.get("key"):
        if p.kind == "anthropic":
            h["x-api-key"] = key
        elif p.kind == "gemini":
            h["x-goog-api-key"] = key
        else:
            h["Authorization"] = "Bearer " + key
    return h | cfg.get("headers", {})


async def discover(p: Provider, load=False):
    if p.kind == "local":
        from backend.store import get

        from . import local

        if load:
            local.require_model()
            await asyncio.to_thread(local.load, get("adapter", ""))
        return [p.model] if local.available() else []
    if p.kind == "mini":
        if load:
            mini.require_model()
            await asyncio.to_thread(mini.load, MODEL.stat().st_mtime_ns)
        return [p.model] if MODEL.is_file() else []
    url = base(p)
    async with httpx.AsyncClient(
        timeout=90 if load else 5, trust_env=False, headers=headers(p)
    ) as client:
        if load:
            if p.kind == "ollama":
                r = await client.post(
                    url + "/api/generate",
                    json={"model": p.model, "stream": False, "keep_alive": "15m"},
                )
            elif p.kind == "lmstudio":
                r = await client.post(
                    url.removesuffix("/v1") + "/api/v1/models/load",
                    json={"model": p.model},
                )
            else:
                raise ValueError(
                    tr(
                        "Сервер управляет загрузкой самостоятельно.",
                        "Loading is managed by this server.",
                    )
                )
            r.raise_for_status()
        r = await client.get(url + ("/api/tags" if p.kind == "ollama" else "/models"))
        r.raise_for_status()
        data = r.json()
        return [
            str(x.get("id") or x.get("name", "")).removeprefix("models/")
            for x in data.get("models", data.get("data", []))
        ]


def payload(p: Provider, messages, system, images):
    url = base(p)
    msgs = [dict(m) for m in messages]
    common = dict(
        model=p.model,
        stream=True,
        temperature=p.temp,
        top_p=p.top_p,
        max_tokens=p.limit,
    )
    if p.kind == "anthropic":
        if images:
            msgs[-1]["content"] = [
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": t, "data": b},
                }
                for t, b in images
            ] + [{"type": "text", "text": msgs[-1]["content"]}]
        return url + "/messages", dict(**common, messages=msgs, system=system)
    if p.kind == "gemini":
        content: list[dict] = [
            dict(
                role="model" if m["role"] == "assistant" else "user",
                parts=[{"text": m["content"]}],
            )
            for m in msgs
        ]
        content[-1]["parts"].extend(
            {"inline_data": {"mime_type": t, "data": b}} for t, b in images
        )
        body = {
            "contents": content,
            "generationConfig": dict(
                temperature=p.temp, topP=p.top_p, topK=p.top_k, maxOutputTokens=p.limit
            ),
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return url + "/models/" + quote(
            p.model, safe=""
        ) + ":streamGenerateContent?alt=sse", body
    if system:
        msgs.insert(0, dict(role="system", content=system))
    if p.kind == "ollama":
        if images:
            msgs[-1]["images"] = [b for _, b in images]
        return url + "/api/chat", dict(
            model=p.model,
            messages=msgs,
            stream=True,
            options=dict(
                temperature=p.temp,
                top_p=p.top_p,
                top_k=p.top_k,
                num_predict=p.limit,
                repeat_penalty=1 + p.penalty,
            ),
        )
    if images:
        msgs[-1]["content"] = [dict(type="text", text=msgs[-1]["content"])] + [
            dict(type="image_url", image_url={"url": f"data:{t};base64,{b}"})
            for t, b in images
        ]
    if p.kind == "openai":
        common["max_completion_tokens"] = common.pop("max_tokens")
    if p.reasoning:
        common["reasoning_effort"] = p.reasoning
        common.pop("temperature")
        common.pop("top_p")
    return url + "/chat/completions", dict(**common, messages=msgs)


async def stream(p: Provider, messages, system="", images=()):
    if p.kind == "local":
        from . import local

        if images:
            raise ValueError(
                tr(
                    "Выберите модель с поддержкой изображений.",
                    "Select a vision model.",
                )
            )
        async for part in local.stream(p, messages, system):
            yield part
        return
    if p.kind == "mini":
        if images:
            raise ValueError(
                tr(
                    "Выберите модель с поддержкой изображений.",
                    "Select a vision model.",
                )
            )
        async for part in mini.stream(p, messages):
            yield part
        return
    if not p.model:
        raise ValueError(
            tr("Выберите модель в настройках.", "Select a model in settings.")
        )
    url, body = payload(p, messages, system, images)
    sent = False
    async with httpx.AsyncClient(
        headers=headers(p), timeout=httpx.Timeout(90, connect=6), trust_env=False
    ) as client:
        for attempt in range(3):
            try:
                async with client.stream("POST", url, json=body) as r:
                    if not sent and r.status_code in (429, 503) and attempt < 2:
                        await asyncio.sleep(2**attempt)
                        continue
                    r.raise_for_status()
                    complete = False
                    async for line in r.aiter_lines():
                        if not line or line.startswith((":", "event:", "id:")):
                            continue
                        line = line.removeprefix("data:").strip()
                        if line == "[DONE]":
                            complete = True
                            break
                        d = json.loads(line)
                        if "error" in d:
                            raise ValueError(tr("Ошибка провайдера", "Provider error"))
                        text = ""
                        if p.kind == "ollama":
                            text = d.get("message", {}).get("content", "")
                            complete = bool(d.get("done"))
                        elif p.kind == "anthropic":
                            text = d.get("delta", {}).get("text", "")
                            complete |= d.get("type") == "message_stop"
                        elif p.kind == "gemini":
                            for c in d.get("candidates", []):
                                text += "".join(
                                    k.get("text", "")
                                    for k in c.get("content", {}).get("parts", [])
                                    if not k.get("thought")
                                )
                                complete |= bool(c.get("finishReason"))
                        elif d.get("choices"):
                            c = d["choices"][0]
                            text = c.get("delta", {}).get("content") or c.get(
                                "text", ""
                            )
                            complete |= bool(c.get("finish_reason"))
                        if text:
                            sent = True
                            yield text
                    if not complete or not sent:
                        raise ValueError(
                            tr("Неполный ответ модели.", "Incomplete model response.")
                        )
                    return
            except httpx.ConnectError, httpx.ConnectTimeout:
                if sent or attempt == 2:
                    raise
                await asyncio.sleep(0.5 * 2**attempt)


async def collect(p, messages, system=""):
    return "".join([x async for x in stream(p, messages, system)])
