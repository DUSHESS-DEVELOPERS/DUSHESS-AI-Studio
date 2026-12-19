"""Нативный выбор инструмента по JSON Schema без повторного запуска действий."""

import hashlib
import json

import httpx

from backend.providers.registry import headers, payload


async def choose(p, messages, system, allowed):
    names = {"fn_" + hashlib.sha256(k.encode()).hexdigest()[:20]: k for k in allowed}
    url, body = payload(p, messages, system, [])
    body.update(
        stream=False,
        tools=[
            {
                "type": "function",
                "function": {
                    "name": key,
                    "description": name
                    + " · "
                    + str(allowed[name]["description"] or ""),
                    "parameters": allowed[name]["schema"],
                },
            }
            for key, name in names.items()
        ],
    )
    async with httpx.AsyncClient(
        headers=headers(p), timeout=90, trust_env=False
    ) as client:
        response = await client.post(url, json=body)
        if response.status_code in (400, 404, 422):
            return None
        response.raise_for_status()
        result = response.json()
        message = (
            result["message"] if p.kind == "ollama" else result["choices"][0]["message"]
        )
        calls = message.get("tool_calls") or []
        if not calls:
            return {}
        fn = calls[0]["function"]
        args = fn.get("arguments") or {}
        return {
            "tool": names[fn["name"]],
            "args": json.loads(args) if isinstance(args, str) else args,
        }
