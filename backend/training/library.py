"""Проверка датасетов и локальные примеры для подключённых моделей."""

import json
import re
import time
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from typing import TypedDict

from pydantic import Field

from backend import store
from backend.config import Schema, tr
from backend.files import writing
from backend.training.builder import normalize_messages
from backend.training.dataset import rows
from backend.training.lessons import check_text, fingerprint
from backend.training.studio import dataset


class Pair(Schema):
    question: str = Field(min_length=1, max_length=32000)
    answer: str = Field(min_length=1, max_length=32000)


class Edition(Schema):
    prefer_last: bool = False
    pairs: list[Pair] = Field(min_length=1, max_length=500)


class SavedDataset(TypedDict):
    name: str
    count: int


class Preview(TypedDict):
    items: list[dict[str, object]]
    more: bool
    size: int
    revision: str


def save(edition) -> SavedDataset:
    content = {}
    for pair in edition.pairs:
        q, a = check_text(pair.question), check_text(pair.answer)
        key = fingerprint(q)
        if key in content and not edition.prefer_last:
            raise ValueError(
                tr("Вопросы повторяются. Уберите дубли.", "Remove duplicate questions.")
            )
        content[key] = json.dumps(dict(question=q, answer=a), ensure_ascii=False)
    path = dataset(f"curated-{time.time_ns()}.jsonl")
    with writing(path) as out:
        out.write("\n".join(content.values()) + "\n")
    return SavedDataset(name=path.name, count=len(content))


def examples(path: Path):
    with path.open("rb") as stream:
        if path.suffix.lower() == ".txt":
            for line in stream:
                text = line.decode("utf-8-sig").strip()
                if text:
                    yield {"text": text}
            return
        for where, row in rows(stream, path.suffix.lower() == ".jsonl"):
            messages = normalize_messages(row)
            if not messages:
                text = row.get("text") if isinstance(row, dict) else row
                if isinstance(text, str) and text.strip():
                    yield {"text": text.strip()}
                    continue
                raise ValueError(where + " · Q&A")
            if messages[0]["role"] == "system":
                messages = messages[1:]
            if not messages or len(messages) % 2:
                raise ValueError(where + " · Q&A")
            for q, a in zip(messages[::2], messages[1::2]):
                if q["role"] != "user" or a["role"] != "assistant":
                    raise ValueError(where + " · user / assistant")
                record = dict(question=q["content"], answer=a["content"])
                if isinstance(row, dict):
                    for key in ["critique", "student", "draft", "reference"]:
                        if isinstance(row.get(key), str):
                            record[key] = row[key]
                    if (
                        type(row.get("score")) in (float, int)
                        and 0 <= row["score"] <= 100
                    ):
                        record["score"] = row["score"]
                yield record


def revision(path):
    stat = path.stat()
    return f"{stat.st_size}-{stat.st_mtime_ns}"


def generated(name):
    return bool(re.fullmatch(r"(?:coach|self|distill|curated)-\d+\.jsonl", name))


class Revision(Schema):
    name: str
    revision: str
    edits: dict[int, Pair | None] = Field(max_length=500)


def verify(path, expected):
    if not path.is_file() or revision(path) != expected:
        raise ValueError(
            tr("Файл изменился. Откройте его заново.", "File changed. Reopen it.")
        )


def revise(request):
    if not generated(request.name):
        raise ValueError("JSONL")
    path = dataset(request.name)
    verify(path, request.revision)
    pairs = []
    remaining = request.edits.copy()
    for i, row in enumerate(examples(path)):
        if i >= 500 or "answer" not in row:
            raise ValueError("1–500 · Q&A")
        pair = (
            remaining.pop(i)
            if i in remaining
            else Pair(question=row["question"], answer=row["answer"])
        )
        if pair is not None:
            pairs.append(pair)
    if remaining or not pairs:
        raise ValueError(tr("Проверьте выбранные пары.", "Check selected pairs."))
    verify(path, request.revision)
    return save(Edition(pairs=pairs))


def preview(name: str, offset: int = 0) -> Preview:
    path = dataset(name)
    if not path.is_file() or offset < 0:
        raise ValueError(
            tr("Файл или позиция недоступны.", "Invalid file or position.")
        )
    version = revision(path)
    items = []
    more = False
    for i, record in enumerate(examples(path)):
        if i < offset:
            continue
        if len(items) >= 10:
            more = True
            break
        item = {}
        for key, value in record.items():
            if isinstance(value, str) and len(value) > 32000:
                item["truncated"] = True
                value = value[:32000]
            item[key] = value
        items.append(item)
    if generated(name):
        verify(path, version)
    return Preview(
        items=items,
        more=more,
        size=path.stat().st_size,
        revision=version if generated(name) else "",
    )


class Profile(Schema):
    provider: str
    model: str
    url: str
    file: str = ""
    instruction: str = Field(default="", max_length=4000)


def profile_key(p):
    # При смене модели или адреса примеры не перейдут другому получателю.
    key = json.dumps([p.id, p.kind, p.url, p.model])
    return "coach:" + sha256(key.encode()).hexdigest()


def profiles(providers):
    result = {}
    for p in providers:
        if p.kind not in ("mini", "local") and p.model:
            value = store.get(profile_key(p))
            if value:
                path = dataset(value["file"])
                if path.is_file() and value.get("revision") == revision(path):
                    result[p.id] = value
    return result


def configure(request):
    p = next((x for x in store.settings().providers if x.id == request.provider), None)
    if (
        not p
        or not p.model
        or p.model != request.model
        or p.url != request.url
        or p.kind in ("mini", "local")
    ):
        raise ValueError(
            tr("Выберите подключённую API-модель.", "Select a configured API model.")
        )
    value = None
    if request.file:
        if not generated(request.file):
            raise ValueError(
                tr("Выберите созданный в Студии файл.", "Select a Studio dataset.")
            )
        path = dataset(request.file)
        if not path.is_file():
            raise ValueError(tr("Датасет не найден.", "Dataset not found."))
        version = revision(path)
        if not index_examples(path, version):
            raise ValueError(
                tr(
                    "Нужна хотя бы одна пара до 4800 символов.",
                    "At least one sample up to 4800 characters is required.",
                )
            )
        verify(path, version)
        value = dict(
            file=request.file, instruction=request.instruction.strip(), revision=version
        )
    store.put(profile_key(p), value)
    return True


@lru_cache(maxsize=3)
def index_examples(path, version):
    entries = []
    for i, item in enumerate(examples(path)):
        if i >= 500 or "question" not in item:
            raise ValueError("1–500 · Q&A")
        q, a = item["question"], item["answer"]
        if len(q) + len(a) <= 4800:
            entries.append((set(fingerprint(q).split()), q, a))
    verify(path, version)
    return entries


def context(p, question):
    if p.kind in ("mini", "local"):
        return "", []
    profile = store.get(profile_key(p))
    if not profile:
        return "", []
    path = dataset(profile["file"])
    if not path.is_file() or revision(path) != profile.get("revision"):
        return "", []
    query = {word for word in fingerprint(question).split() if re.search(r"\w", word)}
    ranked = []
    for i, (words, q, a) in enumerate(index_examples(path, profile["revision"])):
        hits = query & words
        if hits:
            ranked.append((len(hits) / len(query | words), i, q, a))
    messages = []
    budget = 4800
    for _, _, q, a in sorted(ranked, key=lambda a: (-a[0], a[1])):
        if len(messages) >= 6:
            break
        if len(q) + len(a) > budget:
            continue
        messages.extend(
            [dict(role="user", content=q), dict(role="assistant", content=a)]
        )
        budget -= len(q) + len(a)
    return profile["instruction"], messages
