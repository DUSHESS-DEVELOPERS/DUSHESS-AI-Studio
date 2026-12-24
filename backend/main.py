"""Локальный API и собранный веб-клиент обслуживаются с одного адреса."""

import asyncio
import json
import re
import shutil
from contextlib import asynccontextmanager

import httpx
import psutil
from fastapi import APIRouter, FastAPI, HTTPException, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from backend import store
from backend.agents import mcp_client, runtime
from backend.config import (
    DATA,
    LANG,
    MODEL,
    ROOT,
    VERSION,
    RequestChat,
    Server,
    Settings,
    tr,
)
from backend.core.chat import encode, error, events
from backend.files import writing
from backend.providers import local as qwen
from backend.providers.registry import (
    base,
    discover,
    secret_id,
    secrets,
    validate_credentials,
    validate_endpoint,
)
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
    try:
        yield
    finally:
        try:
            await studio.shutdown()
        finally:
            await mcp_client.close()


app = FastAPI(
    version=VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
)
api = APIRouter(prefix="/api", max_body_size=8 * 1024**2)
BULK_LIMIT = 270_000_000
settings_lock = asyncio.Lock()


@app.middleware("http")
async def local(request: Request, call_next):
    response = await local_response(request, call_next)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' blob: data:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    response.headers["X-Frame-Options"] = "DENY"
    if response.status_code >= 400 or request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-store"
    return response


async def local_response(request: Request, call_next):
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    site = request.headers.getlist("sec-fetch-site")
    if (
        not re.fullmatch(r"(127\.0\.0\.1|localhost)(:\d+)?", host)
        or len(request.headers.getlist("host")) != 1
        or (origin is not None and origin != "http://" + host)
        or len(request.headers.getlist("origin")) > 1
        or (
            request.url.path.startswith("/api/")
            and site not in ([], ["none"], ["same-origin"])
        )
    ):
        return JSONResponse({}, 403)
    if request.method != "GET" and request.headers.getlist("x-dushess") != ["1"]:
        return JSONResponse({}, 403)
    length = request.headers.get("content-length", "0")
    if len(request.headers.getlist("content-length")) > 1 or not re.fullmatch(
        "[0-9]{1,20}", length
    ):
        return JSONResponse({}, 400)
    if int(length) > BULK_LIMIT:
        return JSONResponse({}, 413)
    LANG.set(request.headers.get("x-lang", "ru"))
    return await call_next(request)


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


def provider_keys(cfg):
    keys = store.get("provider_keys")
    if keys is not None:
        return set(keys)
    # Идентификаторы ранних версий не различали серверы и модели.
    legacy = set(store.get("keys", [])) - {s.id for s in cfg.servers}
    return {secret_id(p) for p in cfg.providers if p.id in legacy}


@api.get("/state")
def state(q: str = ""):
    with store.connection() as db:
        facts = dict(db.execute("SELECT key,value FROM facts"))
        kb = [dict(x) for x in db.execute("SELECT id,name FROM files WHERE kb=1")]
    cfg = store.settings()
    keys = provider_keys(cfg)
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
        keys=[p.id for p in cfg.providers if secret_id(p) in keys],
    )


@api.get("/health")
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


@api.post("/settings")
async def settings(cfg: Settings):
    if len(set(p.id for p in cfg.providers)) != len(cfg.providers) or not any(
        p.id == "mini" and p.kind == "mini" for p in cfg.providers
    ):
        raise ValueError("provider")
    for values in (cfg.agents, cfg.servers):
        if len({x.id for x in values}) != len(values):
            raise ValueError("id")
    for p in cfg.providers:
        if p.url:
            base(p)
    for server in cfg.servers:
        if server.enabled and not server.address.strip():
            raise ValueError("MCP")
        if server.enabled and server.kind != "stdio":
            validate_endpoint(server.address, mcp=True)
    async with settings_lock:
        previous = store.settings()
        if store.get("provider_keys") is None:
            store.put("provider_keys", sorted(provider_keys(previous)))
        store.put("settings", cfg.model_dump())
        if cfg.servers != previous.servers:
            await mcp_client.close()
    return True


def destination(d, choices):
    p = next((x for x in choices if x.id == d.get("id")), None)
    if p is None:
        raise ValueError(
            tr(
                "Подключение не найдено. Обновите список.",
                "Connection not found. Refresh the list.",
            )
        )
    if "expected" in d:
        current = (
            {"address": p.address, "kind": p.kind, "args": p.args}
            if isinstance(p, Server)
            else {"address": p.url, "kind": p.kind}
        )
        if d["expected"] != current:
            raise HTTPException(
                409,
                tr(
                    "Адрес изменился. Обновите список.",
                    "Connection changed. Refresh the list.",
                ),
            )
    return p


@api.post("/secret", max_body_size=64 * 1024)
async def set_secret(d: dict):
    server = d.get("server", False)
    if not isinstance(server, bool):
        raise ValueError("server")
    async with settings_lock:
        cfg = store.settings()
        p = destination(d, cfg.servers if server else cfg.providers)
        key, h = d.get("key", ""), d.get("headers", {})
        validate_credentials(p, key, h)
        if key or h:
            if not isinstance(p, Server):
                base(p)
            elif not p.address.strip():
                raise ValueError("MCP")
            elif p.kind != "stdio":
                validate_endpoint(p.address, mcp=True)
        await asyncio.to_thread(secrets, p, {"key": key, "headers": h})
        if server:
            await mcp_client.close()
        else:
            keys = provider_keys(cfg)
            if key or h:
                keys.add(secret_id(p))
            else:
                keys.discard(secret_id(p))
            store.put("provider_keys", sorted(keys))
    return True


@api.post("/models")
async def models(d: dict):
    p = destination(d, store.settings().providers)
    return await discover(p, d.get("load", False))


@api.get("/mcp/{sid}/logs")
async def mcp_logs(sid: str):
    c = mcp_client.clients.get(sid)
    return "".join(list(c.log)) if c else ""


@api.post("/mcp")
async def mcp(d: dict):
    c = await mcp_client.connect(destination(d, store.settings().servers))
    return c.info


@api.post("/rules")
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


@api.post("/chat")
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


@api.get("/tree/{cid}")
def tree(cid: int):
    return store.tree(cid)


@api.get("/extensions")
def extensions():
    return {"skills": runtime.skills(), "plugins": runtime.plugins()}


@api.post("/actions")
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


@api.post("/import", max_body_size=BULK_LIMIT)
def import_chat(d: dict):
    return store.restore(d["rows"])


@api.post(
    "/file", max_body_size=BULK_LIMIT, form_limits={"max_files": 1, "max_fields": 0}
)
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


@api.get("/files/{fid}")
def attachment(fid: str):
    with store.connection() as db:
        row = db.execute("SELECT * FROM files WHERE id=?", (fid,)).fetchone()
    if not row or not row["mime"].startswith("image/"):
        raise HTTPException(404)
    return FileResponse(DATA / "attachments" / row["id"], media_type=row["mime"])


@api.get("/download")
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


@api.post("/web")
def web(j: studio.Job):
    from backend.training.web import read_pages

    seeds = list(dict.fromkeys(x.strip() for x in j.query.splitlines() if x.strip()))
    if not 1 <= len(seeds) <= 20:
        raise ValueError("1–20 URL")
    pages, errors = read_pages(seeds, min(20, max(len(seeds), j.count)), j.follow)
    return {"pages": pages, "errors": errors}


@api.post("/github")
def github(d: dict):
    from backend.training.sources import github_tree

    return github_tree(d["query"], d["ref"])


@api.post("/adapter")
def adapter(d: dict):
    name = d["name"]
    if name:
        studio.adapter_path(name)
    store.put("adapter", name)
    return True


@api.get("/studio/dataset")
def preview_dataset(name: str, offset: int = 0):
    return library.preview(name, offset)


@api.post("/studio/dataset", max_body_size=BULK_LIMIT)
def save_dataset(data: library.Edition):
    return library.save(data)


@api.post("/studio/revise")
def revise_dataset(data: library.Revision):
    return library.revise(data)


@api.post("/studio/profile")
def set_profile(data: library.Profile):
    return library.configure(data)


@api.post("/job")
async def job(j: studio.Job):
    studio.start(j)
    return True


@api.post("/job/{action}")
async def control(action: str):
    studio.control(action)
    return True


@api.get("/job")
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


app.include_router(api)
app.mount(
    "/", StaticFiles(directory=ROOT / "frontend/dist", html=True, check_dir=False)
)
