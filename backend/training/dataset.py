"""Чтение JSON / JSONL и компактное представление обучающих примеров."""

import json
import re
from array import array
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import BinaryIO, cast

from backend.training.builder import normalize_messages

SPECIAL = ("<UNK>", "<USER>", "<BOT>", "<END>")
TOKEN = re.compile(r"<\w+>|\w+|\s+|[^\w\s]")
VOCAB_LIMIT = 24_000


@dataclass
class Corpus:
    vocab: dict[str, int]
    samples: list[array[int]]
    token_count: int
    unknown: int
    qa: bool
    characters: int


def parse_json(raw: bytes, location: str) -> object:
    try:
        return json.loads(raw.decode("utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{location}, строка {exc.lineno}, столбец {exc.colno}: {exc.msg}"
        ) from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"{location}: сохраните файл в UTF-8.") from exc
    except RecursionError as exc:
        raise ValueError(f"{location}: слишком глубокая вложенность JSON.") from exc


def rows(stream: BinaryIO, lines: bool) -> Iterator[tuple[str, object]]:
    if lines:
        for number, line in enumerate(stream, 1):
            if line.strip():
                where = f"JSONL, строка {number}"
                yield where, parse_json(line, where)
        return
    value = parse_json(stream.read(), "JSON")
    if isinstance(value, dict):
        obj = cast(dict[str, object], value)
        for name in ("data", "records", "examples"):
            if isinstance(obj.get(name), list):
                value = obj[name]
                break
    if isinstance(value, list):
        items = cast(list[object], value)
        if (
            items
            and isinstance(items[0], dict)
            and ("role" in items[0] or "from" in items[0])
        ):
            yield "JSON", {"messages": items}
        else:
            for i, row in enumerate(items, 1):
                yield f"Запись {i}", row
    else:
        yield "JSON", value


def escape_tags(text: str) -> str:
    # Внутри реплик служебные метки должны оставаться обычным текстом.
    for tag in SPECIAL:
        text = text.replace(tag, "‹" + tag[1:-1] + "›")
    return text


def examples(stream: BinaryIO, lines: bool) -> Iterator[tuple[bool, str]]:
    for where, row in rows(stream, lines):
        messages = normalize_messages(row)
        pairs: list[tuple[str, str]] = []
        if messages:
            if messages[0]["role"] == "system":
                messages = messages[1:]
            if (
                not messages
                or len(messages) % 2
                or any(
                    m["role"] != ("assistant" if i % 2 else "user")
                    for i, m in enumerate(messages)
                )
            ):
                raise ValueError(
                    f"{where}: ожидаются пары user и assistant после необязательного system."
                )
            pairs = [
                (m["content"], n["content"])
                for m, n in zip(messages[::2], messages[1::2])
            ]
        else:
            raw = (
                cast(dict[str, object], row).get("text")
                if isinstance(row, dict)
                else row
            )
            if not isinstance(raw, str) or not raw.strip():
                raise ValueError(
                    f"{where}: нужны messages, question/answer, instruction/output или text."
                )
            pairs = [(raw.strip(), "")]
        for question, answer in pairs:
            for part in (question, answer):
                try:
                    part.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise ValueError(f"{where}: повреждённый символ Unicode.") from exc
            if answer:
                yield (
                    True,
                    f"<USER> {escape_tags(question)} <BOT> {escape_tags(answer)} <END>",
                )
            else:
                yield False, escape_tags(question)


def prepare(source: Path | bytes, lines: bool) -> Corpus:
    """Два прохода позволяют обойтись без списка всех слов большого файла."""
    counts: Counter[str] = Counter()
    qa: bool | None = None
    characters = 0
    with source.open("rb") if isinstance(source, Path) else BytesIO(source) as stream:
        for mode, text in examples(stream, lines):
            if qa is not None and qa != mode:
                raise ValueError("Разделите диалоги и обычный текст на два файла.")
            qa = mode
            characters += len(text)
            counts.update(TOKEN.findall(text))
        if qa is None:
            raise ValueError("В датасете нет записей.")
        vocab = {token: i for i, token in enumerate(SPECIAL)}
        for token, _ in counts.most_common(VOCAB_LIMIT):
            if len(vocab) >= VOCAB_LIMIT:
                break
            if token not in vocab:
                vocab[token] = len(vocab)
        unknown = sum(n for t, n in counts.items() if t not in vocab)
        total = counts.total()
        del counts
        stream.seek(0)
        samples: list[array[int]] = []
        for i, (_, text) in enumerate(examples(stream, lines), 1):
            ids = array("H", (vocab.get(t, 0) for t in TOKEN.findall(text)))
            if len(ids) < 2:
                raise ValueError(f"Пример {i}: нужно хотя бы два токена.")
            samples.append(ids)
    return Corpus(vocab, samples, total, unknown, qa, characters)
