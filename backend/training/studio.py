"""Отдельный обучающий процесс, управление заданиями и формирование пар."""

import asyncio
import json
import multiprocessing as mp
import re
import time
from dataclasses import asdict
from pathlib import Path
from threading import Thread
from typing import Literal

from pydantic import Field

from backend import store
from backend.config import DATA, MODEL, Schema, tr
from backend.core.chat import error
from backend.providers import local, mini
from backend.providers.registry import collect
from backend.training import lessons


class Job(Schema):
    source: Literal[
        "file", "feedback", "web", "github", "hf", "distill", "prompts", "self", "coach"
    ] = "file"
    file: str = ""
    query: str = ""
    ref: str = "HEAD"
    selected: list[str] = []
    split: str = "train"
    count: int = Field(default=3, ge=1, le=50000)
    teacher: str = ""
    teacher_model: str = Field(default="", max_length=256)
    student: str = "mini"
    epochs: int = Field(default=1, ge=1, le=100)
    batch: int = Field(default=4, ge=1, le=64)
    width: int = Field(default=128, ge=16, le=4096)
    dim: int = Field(default=128, ge=16, le=512)
    heads: int = Field(default=4, ge=1, le=16)
    layers: int = Field(default=2, ge=1, le=8)
    rate: float = Field(default=0.0003, gt=0, le=0.01)
    resume: bool = True
    validate_set: bool = True
    follow: bool = False
    finetune: bool = False
    min_score: int = Field(default=0, ge=0, le=100)
    lora: bool = False
    base_adapter: str = Field(default="", pattern=r"^(?:lora-[0-9]{1,24})?$")


def adapter_path(name):
    if not isinstance(name, str) or not re.fullmatch(r"lora-[0-9]{1,24}", name):
        raise ValueError("adapter")
    root = DATA / "models" / "adapters"
    path = root / name
    if (
        path.is_symlink()
        or path.resolve().parent != root.resolve()
        or any(
            not f.is_file() or f.is_symlink()
            for f in (path / "adapter_config.json", path / "adapter_model.safetensors")
        )
    ):
        raise ValueError(tr("Адаптер недоступен.", "Adapter unavailable."))
    return path


def dataset(name):
    if name != Path(name).name or not name or ":" in name or name in (".", ".."):
        raise ValueError("filename")
    path = DATA / "datasets" / name
    if path.is_symlink() or path.suffix.lower() not in (".json", ".jsonl", ".txt"):
        raise ValueError("format")
    return path


def rows_data(rows):
    from backend.training.dataset import prepare

    return prepare(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows).encode(), True
    )


def corpus(j: Job):
    from backend.training.dataset import prepare

    if j.source == "feedback":
        return rows_data(store.lessons())
    if j.source == "prompts":
        return rows_data([{"text": "\n".join(store.get("prompts", [])[-20:])}])
    if j.source == "web":
        from backend.training.web import read_pages, web_corpus

        seeds = j.query.strip().splitlines()
        if not 1 <= len(seeds) <= 20:
            raise ValueError("1–20")
        pages, errors = read_pages(seeds, min(20, max(len(seeds), j.count)), j.follow)
        if not pages:
            raise ValueError(str(errors)[:150])
        return web_corpus(pages)
    if j.source in ("github", "hf"):
        from backend.training.sources import github_files, github_tree, huggingface

        if j.source == "hf":
            return huggingface(
                j.query, j.ref if j.ref != "HEAD" else "", j.split, j.count
            )[0]
        return github_files(github_tree(j.query, j.ref), j.selected)
    path = dataset(j.file)
    if path.suffix.lower() == ".txt":
        text = path.read_text("utf-8-sig")
        if j.split == "qa":
            groups = [
                x.strip().splitlines() for x in re.split(r"\n\s*\n", text) if x.strip()
            ]
            if any(len(x) < 2 for x in groups):
                raise ValueError("Q&A")
            return rows_data(
                [{"question": x[0], "answer": "\n".join(x[1:])} for x in groups]
            )
        return rows_data([{"text": text}])
    return prepare(path, path.suffix.lower() == ".jsonl")


def worker(j, pipe):
    try:
        if j.lora:
            from backend.training.lora import fit

            return fit(j, pipe)
        from backend.training.engine import Plan, Run, device

        data = corpus(j)
        if j.dim % j.heads:
            raise ValueError("dim / heads")
        job = Run(
            Plan(
                j.epochs,
                j.dim,
                j.heads,
                j.layers,
                j.width,
                j.batch,
                j.rate,
                j.validate_set,
                j.source,
                j.resume and MODEL.exists(),
            )
        )
        thread = Thread(target=job.execute, args=(data,))
        thread.start()
        while True:
            if pipe.poll(0.18):
                job.control(pipe.recv())
            state = job.snapshot()
            out = asdict(state)
            out.update(
                device=device.type, samples=len(data.samples), vocab=len(data.vocab)
            )
            out["curve"] = out["curve"][-250:]
            pipe.send(out)
            if state.phase in ("failed", "done", "stopped", "early", "retained"):
                break
        thread.join()
    except Exception as exc:
        pipe.send({"phase": "failed", "error": str(exc)[:400]})
    finally:
        pipe.close()


state = {"phase": "idle", "log": []}
process = None
channel = None
task = None
suspended = asyncio.Event()
suspended.set()


def log(text, color="36"):
    state["log"] = (state["log"] + [f"\033[{color}m{text}\033[0m"])[-300:]


async def distill(j, course=None):
    course = course or lessons.plan(j)
    name = await lessons.run(
        j,
        course,
        state=state,
        collect=collect,
        log=log,
        suspended=suspended,
        dataset=dataset,
    )
    if j.finetune:
        log(
            tr(
                "Пары сохранены. Переход к обучению.", "Pairs saved. Starting training."
            ),
            "35",
        )
        state.update(stage="weights", phase="setup", completed=0, total=0)
        await train(j.model_copy(update={"source": "file", "file": name}))
    else:
        state.update(phase="done", stage="saved")


async def train(j):
    global process, channel
    ctx = mp.get_context("spawn")
    channel, child = ctx.Pipe()
    process = ctx.Process(target=worker, args=(j, child))
    try:
        try:
            process.start()
        finally:
            child.close()
        await watch_worker()
        await asyncio.to_thread(process.join, 8)
    finally:
        if process.is_alive():
            process.terminate()
            await asyncio.to_thread(process.join, 4)
        channel.close()
        process = channel = None


async def watch_worker():
    if channel is None or process is None:
        raise RuntimeError("worker")
    last_step = 0
    while True:
        await asyncio.sleep(0.2)
        if channel.poll():
            try:
                d = channel.recv()
                # При задержке интерфейса читаем накопившиеся снимки без отставания.
                for _ in range(32):
                    if (
                        d["phase"] in ("failed", "done", "stopped", "early", "retained")
                        or not channel.poll()
                    ):
                        break
                    d.update(channel.recv())
            except EOFError:
                raise RuntimeError("worker")
            if (
                d.get("completed") != state.get("completed")
                or d["phase"] != state["phase"]
            ):
                line = f"{d['phase']} · {d.get('completed', 0)}/{d.get('total', 0)}"
                if d.get("loss") is not None:
                    line += f" · loss {d['loss']:.4f}"
                if d.get("validation") is not None:
                    line += f" · val {d['validation']:.4f}"
                log(line)
            state.update(d)
            if (
                d.get("completed", 0) % 10 == 0
                and d.get("completed", 0)
                and last_step != d["completed"]
            ):
                last_step = d["completed"]
                store.put("last_job", state)
            if d["phase"] in ("failed", "done", "stopped", "early", "retained"):
                break
        elif not process.is_alive():
            raise RuntimeError("worker")


async def execute(j, course=None):
    try:
        await suspended.wait()
        # Не отправляем запрос платному учителю, пока локальный ученик недоступен.
        required = {course.teacher.kind} if course else set()
        if j.lora and (not course or j.finetune):
            required.add("local")
        if course and not course.solo:
            required.add(course.student.kind)
        if "local" in required:
            local.require_model()
        if "mini" in required:
            mini.require_model()
        if j.source in lessons.GENERATORS:
            await distill(j, course)
        else:
            await train(j)
    except asyncio.CancelledError:
        state.update(phase="stopped")
    except Exception as exc:
        state.update(phase="failed", error=error(exc))
    finally:
        if state.get("error"):
            log(state["error"], "31")
        store.put("last_job", state)


def start(j):
    global task
    if task and not task.done():
        raise ValueError(tr("Задание уже выполняется.", "Job already running."))
    course = lessons.plan(j) if j.source in lessons.GENERATORS else None
    if (not course or j.finetune) and not j.lora and j.dim % j.heads:
        raise ValueError(
            tr(
                "Размер эмбеддинга должен делиться на число голов.",
                "Embedding size must be divisible by head count.",
            )
        )
    if j.base_adapter:
        if not j.lora or (course and not j.finetune):
            raise ValueError("LoRA")
        adapter_path(j.base_adapter)
    if j.source == "file" and not dataset(j.file).is_file():
        raise ValueError(tr("Датасет не найден.", "Dataset not found."))
    state.clear()
    state.update(phase="setup", log=[], source=j.source, job_id=str(time.time_ns()))
    suspended.set()
    log("DUSHESS · " + j.source)
    store.put("last_job", state)
    task = asyncio.create_task(execute(j, course))
    # Остановка до первого прохода цикла не попадает в обработчик execute.
    task.add_done_callback(stopped_before_start)


def stopped_before_start(finished):
    if finished is task and finished.cancelled():
        state.update(phase="stopped")
        store.put("last_job", state)


def control(action):
    if action not in ("stop", "pause", "resume"):
        raise ValueError("action")
    if not task or task.done():
        return
    if process and process.is_alive() and channel is not None and not channel.closed:
        try:
            channel.send(action)
        except BrokenPipeError, EOFError:
            return
    elif action == "stop":
        task.cancel()
    elif action == "pause":
        if suspended.is_set():
            state["previous_phase"] = state["phase"]
            suspended.clear()
            state.update(phase="paused")
    elif action == "resume" and not suspended.is_set():
        suspended.set()
        state.update(phase=state.pop("previous_phase", "setup"))


async def shutdown():
    control("stop")
    if task:
        try:
            await asyncio.wait_for(task, 8)
        except asyncio.CancelledError, TimeoutError:
            pass
    if process and process.is_alive():
        process.terminate()
        await asyncio.to_thread(process.join, 4)


def collect_prompt(text):
    if (
        not 8 <= len(text) <= 4096
        or text.startswith("/")
        or re.search(r"парол|ключ|password|secret|token|https?://|@|\d{6,}", text, re.I)
    ):
        return
    items = store.get("prompts", []) + [text]
    store.put("prompts", items[-100:])
    count = store.get("prompt_count", 0) + 1
    store.put("prompt_count", count)
    if count % 5 == 0 and MODEL.exists() and (not task or task.done()):
        start(Job(source="prompts"))
