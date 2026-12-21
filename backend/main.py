"""Локальный API и собранный веб-клиент обслуживаются с одного адреса."""

import asyncio
import json
import re
import shutil
from contextlib import asynccontextmanager

import httpx
import psutil
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend import store
from backend.agents import mcp_client, runtime
from backend.config import DATA, LANG, MODEL, ROOT, VERSION, RequestChat, Settings, tr
from backend.core.chat import encode, error, events
from backend.files import writing
from backend.providers import local as qwen
from backend.providers.registry import discover, secrets
from backend.tools import documents
from backend.training import library, studio


@asynccontextmanager
async def lifespan(app):
    store.init()
    studio.state.update(store.get("last_job", {}))
    if studio.state["phase"] not in (
        "idle",
        "done",
        "early",
        "failed",
        "retained",
        "stopped",
    ):
        studio.state["phase"] = "stopped"
        studio.log("DUSHESS · interrupted", "33")
    yield
    await studio.shutdown()
    await mcp_client.close()


app = FastAPI(
    version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
)


@app.middleware("http")
async def local(request: Request, call_next):
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if (
        not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", host)
        or (origin is not None and origin != "http://" + host)
        or len(request.headers.getlist("origin")) > 1
    ):
        return JSONResponse({}, 403)
    if request.method != "GET" and request.headers.get("x-dushess") != "1":
        return JSONResponse({}, 403)
    length = request.headers.get("content-length", "0")
    if not re.fullmatch("[0-9]{1,20}", length):
        return JSONResponse({}, 400)
    if int(length) > 270000000:
        return JSONResponse({}, 413)
    LANG.set(request.headers.get("x-lang", "ru"))
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' blob: data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    if request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def validation(req, e):
    return JSONResponse(
        {"error": " · ".join(str(x) for x in e.errors()[0]["loc"])}, 422
    )


@app.exception_handler(ValueError)
@app.exception_handler(KeyError)
@app.exception_handler(FileExistsError)
@app.exception_handler(httpx.HTTPError)
@app.exception_handler(Exception)
async def fail(req, e):
    return JSONResponse({"error": error(e)}, 400)


@app.get("/api/state")
def state(q: str = ""):
    with store.connection() as db:
        facts = dict(db.execute("SELECT key,value FROM facts"))
        kb = [dict(x) for x in db.execute("SELECT id,name FROM files WHERE kb=1")]
    cfg = store.settings()
    return dict(
        version=VERSION,
        settings=cfg,
        profiles=library.profiles(cfg.providers),
        chats=store.chats(q),
        facts=facts,
        kb=kb,
        skills=runtime.skills(),
        plugins=runtime.plugins(),
        rules=runtime.read_rules(),
        wasm=(ROOT / "data/runtime/python.zip").is_file(),
        datasets=[
            p.name
            for p in (DATA / "datasets").iterdir()
            if p.is_file()
            and not p.is_symlink()
            and p.suffix.lower() in (".json", ".jsonl", ".txt")
        ],
        model=MODEL.is_file(),
        local=qwen.available(),
        adapters=[
            f.parent.name
            for f in (DATA / "models/adapters").glob("*/adapter_model.safetensors")
            if not f.parent.name.startswith(".")
        ],
        adapter=store.get("adapter", ""),
        feedback=len(store.lessons()),
        keys=store.get("keys", []),
    )


@app.get("/api/health")
def health():
    mem = psutil.virtual_memory()
    stats: dict[str, object] = dict(
        ram=mem.used,
        total=mem.total,
        gpu=None,
        servers={k: bool(v.session) for k, v in mcp_client.clients.items()},
    )
    try:
        import pynvml as nv

        nv.nvmlInit()
        try:
            gpu = nv.nvmlDeviceGetHandleByIndex(0)
            v = nv.nvmlDeviceGetMemoryInfo(gpu)
            stats.update(gpu=nv.nvmlDeviceGetName(gpu), vram=v.used, vtotal=v.total)
        finally:
            nv.nvmlShutdown()
    except (ImportError, RuntimeError, OSError) as exc:
        stats.update(reason=type(exc).__name__)
    except Exception as exc:
        stats.update(reason=type(exc).__name__)
    return stats


@app.post("/api/settings")
async def settings(cfg: Settings):
    if len(set(p.id for p in cfg.providers)) != len(cfg.providers) or not any(
        p.id == "mini" and p.kind == "mini" for p in cfg.providers
    ):
        raise ValueError("provider")
    for values in (cfg.agents, cfg.servers):
        if len({x.id for x in values}) != len(values):
            raise ValueError("id")
    for p in cfg.servers:
        if p.enabled and not p.address.strip():
            raise ValueError("MCP")
    if cfg.servers != store.settings().servers:
        await mcp_client.close()
    store.put("settings", cfg.model_dump())
    return True


@app.post("/api/secret")
async def set_secret(d: dict):
    cfg = store.settings()
    server = d.get("server", False)
    p = next(x for x in (cfg.servers if server else cfg.providers) if x.id == d["id"])
    h = d.get("headers", {})
    if not isinstance(h, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in h.items()
    ):
        raise ValueError("headers")
    await asyncio.to_thread(secrets, p, {"key": d.get("key", ""), "headers": h})
    if server:
        await mcp_client.close()
    keys = set(store.get("keys", []))
    if d.get("key") or h:
        keys.add(p.id)
    else:
        keys.discard(p.id)
    store.put("keys", list(keys))
    return True


@app.post("/api/models")
async def models(d: dict):
    p = next((x for x in store.settings().providers if x.id == d["id"]), None)
    if p is None:
        raise ValueError(
            tr(
                "Модель не найдена. Обновите список.",
                "Model not found. Refresh the list.",
            )
        )
    return await discover(p, d.get("load", False))


@app.get("/api/mcp/{sid}/logs")
async def mcp_logs(sid: str):
    c = mcp_client.clients.get(sid)
    return "".join(list(c.log)) if c else ""


@app.post("/api/mcp")
async def mcp(d: dict):
    c = await mcp_client.connect(
        next(s for s in store.settings().servers if s.id == d["id"])
    )
    return c.info


@app.post("/api/rules")
def rules(d: dict):
    path = runtime.RULES[d["scope"]]
    if (
        path.is_symlink()
        or not isinstance(d.get("text"), str)
        or len(d["text"]) > 50000
    ):
        raise ValueError("rules")
    with writing(path, replace=True) as out:
        out.write(d["text"])
    return True


@app.post("/api/chat")
async def chat(req: RequestChat):
    if not req.question.strip():
        raise HTTPException(422)
    gen = events(req)
    first = await anext(gen)

    async def deliver():
        try:
            yield first
            async for e in gen:
                yield e
        finally:
            await gen.aclose()

    return StreamingResponse(deliver(), media_type="text/event-stream")


@app.get("/api/tree/{cid}")
def tree(cid: int):
    return store.tree(cid)


@app.get("/api/extensions")
def extensions():
    return {"skills": runtime.skills(), "plugins": runtime.plugins()}


@app.post("/api/actions")
async def actions(d: dict):
    vote = None
    op = d["op"]
    key = d.get("id")
    with store.connection() as db:
        if op == "vote":
            vote = int(d["vote"])
            if vote not in (-1, 0, 1):
                raise ValueError("vote")
            db.execute(
                "UPDATE nodes SET vote=?,correction=? WHERE id=?",
                (vote, d.get("correction", "")[:60000], key),
            )
        elif op == "branch":
            db.execute(
                "UPDATE chats SET leaf=? WHERE id=(SELECT chat FROM nodes WHERE id=?)",
                (key, key),
            )
        elif op == "delete":
            # Разрываем цепочку в одной транзакции до каскадного удаления.
            # Иначе длинные ветки превышают предел вложенности триггеров SQLite.
            db.execute(
                "UPDATE nodes SET parent=NULL WHERE chat=? AND parent IS NOT NULL",
                (key,),
            )
            db.execute("DELETE FROM chats WHERE id=?", (key,))
        elif op == "clear":
            db.execute("UPDATE nodes SET parent=NULL WHERE parent IS NOT NULL")
            db.execute("DELETE FROM chats")
            for (fid,) in db.execute(
                "SELECT id FROM files WHERE kb=0 AND mime LIKE 'image/%'"
            ):
                if re.fullmatch("[a-f0-9]{32}", fid):
                    (DATA / "attachments" / fid).unlink(missing_ok=True)
            db.execute("DELETE FROM files WHERE kb=0")
            db.execute("DELETE FROM meta WHERE key IN ('prompts','prompt_count')")
        elif op == "forget":
            db.execute("DELETE FROM facts WHERE key=?", (key,))
        elif op == "file":
            if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{32}", key):
                raise ValueError("id")
            db.execute("DELETE FROM files WHERE id=?", (key,))
            (DATA / "attachments" / key).unlink(missing_ok=True)
        elif op == "undo":
            row = db.execute(
                "SELECT * FROM nodes WHERE id=? AND vote!=1 AND NOT EXISTS(SELECT 1 FROM nodes WHERE parent=?)",
                (key, key),
            ).fetchone()
            if not row:
                raise ValueError("branch")
            db.execute("DELETE FROM nodes WHERE id=?", (key,))
            db.execute(
                "UPDATE chats SET leaf=coalesce(?,(SELECT max(id) FROM nodes WHERE chat=?)) WHERE id=?",
                (row["parent"], row["chat"], row["chat"]),
            )
        else:
            raise ValueError("op")
    if (
        op == "vote"
        and vote == 1
        and store.settings().approve_train
        and (not studio.task or studio.task.done())
    ):
        studio.start(studio.Job(source="feedback"))
    return True


@app.post("/api/import")
def import_chat(d: dict):
    return store.restore(d["rows"])


@app.post("/api/file")
def upload(file: UploadFile, mode: str = "chat"):
    name = file.filename or "file"
    if mode == "dataset":
        path = studio.dataset(name)
        if file.size == 0:
            raise ValueError(tr("Файл пуст.", "File is empty."))
        if file.size and file.size > 256 * 1024**2:
            raise ValueError("256 MiB")
        with writing(path, binary=True) as f:
            shutil.copyfileobj(file.file, f)
        return {"name": name}
    return documents.upload(name, file.file.read(16777217), mode == "kb")


@app.get("/api/files/{fid}")
def attachment(fid: str):
    with store.connection() as db:
        row = db.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    if not row or not row["mime"].startswith("image/"):
        raise HTTPException(404)
    return FileResponse(DATA / "attachments" / row["id"], media_type=row["mime"])


@app.get("/api/download")
def download(name: str):
    if name == "feedback":
        return StreamingResponse(
            (json.dumps(x, ensure_ascii=False) + "\n" for x in store.lessons()),
            media_type="application/x-ndjson",
            headers={"Content-Disposition": "attachment; filename=feedback.jsonl"},
        )
    path = MODEL if name == "weights" else studio.dataset(name)
    if not path.is_file():
        raise HTTPException(404, tr("Файл не найден.", "File not found."))
    return FileResponse(path, filename=path.name)


@app.post("/api/web")
def web(j: studio.Job):
    from backend.training.web import read_pages

    seeds = list(dict.fromkeys(x.strip() for x in j.query.splitlines() if x.strip()))
    if not 1 <= len(seeds) <= 20:
        raise ValueError("1–20 URL")
    pages, errors = read_pages(seeds, min(20, max(len(seeds), j.count)), j.follow)
    return {"pages": pages, "errors": errors}


@app.post("/api/github")
def github(d: dict):
    from backend.training.sources import github_tree

    return github_tree(d["query"], d["ref"])


@app.post("/api/adapter")
def adapter(d: dict):
    name = d["name"]
    if name:
        studio.adapter_path(name)
    store.put("adapter", name)
    return True


@app.get("/api/studio/dataset")
def preview_dataset(name: str, offset: int = 0):
    return library.preview(name, offset)


@app.post("/api/studio/dataset")
def save_dataset(data: library.Edition):
    return library.save(data)


@app.post("/api/studio/revise")
def revise_dataset(data: library.Revision):
    return library.revise(data)


@app.post("/api/studio/profile")
def set_profile(data: library.Profile):
    return library.configure(data)


@app.post("/api/job")
async def job(j: studio.Job):
    studio.start(j)
    return True


@app.post("/api/job/{action}")
async def control(action: str):
    studio.control(action)
    return True


@app.get("/api/job")
async def progress():
    async def updates():
        before = ""
        while True:
            payload = encode(studio.state)
            if payload != before:
                yield payload
                before = payload
            await asyncio.sleep(0.35)

    return StreamingResponse(updates(), media_type="text/event-stream")


app.mount(
    "/", StaticFiles(directory=ROOT / "frontend/dist", html=True, check_dir=False)
)
