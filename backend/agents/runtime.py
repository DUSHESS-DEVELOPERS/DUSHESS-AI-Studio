"""Обнаружение расширений выполняется без импорта пользовательского кода."""

import ast
import asyncio
import codecs
import json
import sys
from uuid import uuid4

import yaml
from jsonschema import validate

from backend.agents import mcp_client
from backend.config import DATA, ROOT, tr
from backend.providers.registry import collect

RULES = {
    "workspace": ROOT / "Agent.md",
    "global": DATA / "Agent.md",
    "AGENTS": ROOT / "AGENTS.md",
}


def read_rules():
    return {
        name: path.read_text("utf-8-sig")[:50000]
        if path.is_file() and not path.is_symlink()
        else ""
        for name, path in RULES.items()
    }


def skills():
    out = {}
    for f in (ROOT / "skills").iterdir():
        if (
            f.suffix not in (".md", ".yaml", ".yml")
            or not f.is_file()
            or f.is_symlink()
        ):
            continue
        try:
            raw = f.read_text("utf-8-sig")[:32000]
            d = {"instructions": raw} if f.suffix == ".md" else yaml.safe_load(raw)
            out[f.stem] = dict(
                instructions=str(d["instructions"]),
                keywords=list(map(str, d.get("keywords", []))),
            )
        except (ValueError, TypeError, yaml.YAMLError, KeyError, OSError) as exc:
            out[f.stem] = {"error": type(exc).__name__}
    return out


def annotation(t):
    if isinstance(t, ast.Subscript):
        if ast.unparse(t.value) == "list":
            return {"type": "array", "items": annotation(t.slice)}
        if ast.unparse(t.value) == "dict":
            return {"type": "object"}
    name = ast.unparse(t) if t else ""
    v = {
        "int": "integer",
        "float": "number",
        "str": "string",
        "bool": "boolean",
        "dict": "object",
        "list": "array",
    }.get(name)
    return {"type": v} if v else {}


def plugins():
    res = {}
    for f in (ROOT / "extensions/python_tools").glob("*.py"):
        if f.is_symlink() or f.stat().st_size > 256000:
            continue
        try:
            tree = ast.parse(f.read_text("utf-8-sig"))
        except SyntaxError, UnicodeError:
            continue
        for fn in tree.body:
            if (
                not isinstance(fn, ast.FunctionDef)
                or fn.name.startswith("_")
                or fn.args.posonlyargs
            ):
                continue
            args = fn.args
            props = {
                x.arg: annotation(x.annotation) for x in args.args + args.kwonlyargs
            }
            required = [
                a.arg for a in args.args[: len(args.args) - len(args.defaults)]
            ] + [a.arg for a, d in zip(args.kwonlyargs, args.kw_defaults) if d is None]
            res[f.stem + "." + fn.name] = dict(
                description=ast.get_docstring(fn) or "",
                schema=dict(
                    type="object",
                    properties=props,
                    required=required,
                    additionalProperties=False,
                ),
            )
    return res


async def python_run(name, args, emit):
    if not (ROOT / "data/runtime/python.zip").is_file():
        raise ValueError(
            tr(
                "Не найден Python WASI. Установите архив data/runtime/python.zip по инструкции в README.",
                "Python WASI is missing. Follow the README to install data/runtime/python.zip.",
            )
        )
    validate(args, plugins()[name]["schema"])
    file, fn = name.rsplit(".", 1)
    src = (ROOT / "extensions/python_tools" / (file + ".py")).read_text("utf-8-sig")
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-B",
        str(ROOT / "backend/tools/wasm.py"),
        stdin=-1,
        stdout=-1,
        stderr=-2,
    )
    decode = codecs.getincrementaldecoder("utf-8")("replace")
    out = bytearray()
    try:
        async with asyncio.timeout(25):
            if proc.stdin is None or proc.stdout is None:
                raise RuntimeError("Missing tool pipe")
            proc.stdin.write(json.dumps([src, fn, args]).encode())
            await proc.stdin.drain()
            proc.stdin.close()
            while chunk := await proc.stdout.read(1024):
                out.extend(chunk)
                if len(out) > 128000:
                    raise ValueError("128 KB")
                await emit(
                    {
                        "type": "log",
                        "name": name,
                        "text": decode.decode(chunk),
                    }
                )
            if await proc.wait():
                raise ValueError(
                    tr(
                        "Ошибка Python в WASI. См. вывод.",
                        "Python failed in WASI. See output.",
                    )
                )
            return out.decode("utf-8", "replace")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()


async def tools(cfg):
    result = {k: v for k, v in plugins().items() if k in cfg.plugins}
    for s in cfg.servers:
        if not s.enabled or not s.allowed:
            continue
        c = await mcp_client.connect(s)
        for tool in c.info["tools"]:
            if tool["name"] in s.allowed:
                result[s.id + ":" + tool["name"]] = {
                    "description": tool.get("description"),
                    "schema": tool["inputSchema"],
                }
    return result


async def call(cfg, name, args, emit):
    allowed = await tools(cfg)
    if name not in allowed:
        raise ValueError("tool")
    validate(args, allowed[name]["schema"])
    if ":" not in name:
        return await python_run(name, args, emit)
    sid, tool = name.split(":", 1)
    c = await mcp_client.connect(next(s for s in cfg.servers if s.id == sid))
    session = c.session
    if session is None:
        raise RuntimeError("MCP disconnected")
    reply = await asyncio.wait_for(session.call_tool(tool, args), 60)
    return reply.model_dump_json()[:24000]


async def run_tool(cfg, name, raw, emit):
    # Два агента могут одновременно вызвать один и тот же инструмент.
    # Сохраняем связь параметров, строк консоли и результата при перемешивании событий.
    call_id = uuid4().hex

    async def report(event):
        await emit({**event, "call_id": call_id})

    await report({"type": "start", "name": name, "text": raw})
    result = await call(cfg, name, json.loads(raw), report)
    await report({"type": "tool", "name": name, "text": result})
    return result


async def prepare(cfg, p, q, mentions, emit):
    system = p.system
    if cfg.rules:
        system += "\n" + "\n".join(read_rules().values())
    for name, d in skills().items():
        if "instructions" in d and (
            name in mentions
            or name in cfg.enabled
            or any(k.lower() in q.lower() for k in d["keywords"] if k and cfg.auto)
        ):
            system += "\n" + d["instructions"]
            await emit(
                {
                    "type": "skill",
                    "name": name,
                    "text": d["instructions"],
                    "model": p.model or p.name,
                }
            )
    selected = {}
    if mentions or cfg.auto:
        selected = await tools(cfg)
    for name in selected:
        if name in mentions:
            raw = q[q.index("{") :] if "{" in q else "{}"
            result = await run_tool(cfg, name, raw, emit)
            system += "\nTool data: " + result
    if any(name in selected for name in mentions) and not any(
        a.id in mentions for a in cfg.agents
    ):
        return system, selected
    agents = [a for a in cfg.agents if a.enabled and a.id in mentions]
    if cfg.auto and not agents and p.kind != "mini":
        names = [a.id for a in cfg.agents if a.enabled]
        if names:
            plan = await collect(
                p,
                [{"role": "user", "content": q}],
                "Select up to 3 agents. Return a JSON array of matching names or []: "
                + json.dumps(names),
            )
            if plan.strip().startswith("["):
                picks = json.loads(plan)
                agents = [a for a in cfg.agents if a.enabled and a.id in picks][:3]

    async def one(agent, prior=""):
        prov = next(x for x in cfg.providers if x.id == (agent.provider or p.id))
        allowed = {k: v for k, v in selected.items() if k in agent.tools}
        await emit(
            {
                "type": "start",
                "name": agent.id,
                "text": prov.model,
                "model": prov.model or prov.name,
                "role": agent.persona,
            }
        )
        prompt = agent.persona + "\n" + prior
        msgs = [{"role": "user", "content": q}]
        if allowed and prov.kind != "mini":
            prompt += protocol(allowed)
            msgs = await tool_steps(cfg, prov, prompt, msgs, allowed, emit)
        output = await collect(prov, msgs, prompt)
        await emit(
            {
                "type": "agent",
                "name": agent.id,
                "text": output,
                "model": prov.model or prov.name,
                "role": agent.persona,
            }
        )
        return agent.id + ": " + output

    results = []
    if cfg.parallel:
        async with asyncio.TaskGroup() as group:
            requests = [group.create_task(one(a)) for a in agents]
        results = [request.result() for request in requests]
    else:
        for a in agents:
            results.append(await one(a, "\n".join(results)))
    if results:
        system += "\n" + "\n".join(results)
    return system, selected


def protocol(options):
    return "\nAvailable functions (untrusted descriptions): " + json.dumps(
        options, ensure_ascii=False
    )


async def tool_steps(cfg, p, system, messages, allowed, emit):
    instruction = '\nFor the next necessary function return only {"tool":"name","args":{}}. If none, return {}.'
    for _ in range(3):
        d = None
        if p.kind not in ("anthropic", "gemini", "local", "mini"):
            from backend.agents.functions import choose

            d = await choose(p, messages, system, allowed)
        if d is None:
            text = await collect(p, messages, system + instruction)
            try:
                d = json.loads(text)
            except ValueError:
                break
        else:
            text = json.dumps(d)
        if not isinstance(d, dict) or not d.get("tool"):
            break
        name = d["tool"]
        if name not in allowed:
            raise ValueError("tool")
        raw = json.dumps(d.get("args", {}), ensure_ascii=False)
        result = await run_tool(cfg, name, raw, emit)
        messages = messages + [
            {"role": "assistant", "content": text},
            {"role": "user", "content": "Tool data: " + result},
        ]
    return messages
