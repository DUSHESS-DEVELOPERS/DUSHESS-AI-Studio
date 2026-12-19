#!/usr/bin/env python3
"""Сборка русскоязычных диалогов в ChatML JSONL. Параметры: --help."""

import argparse
import hashlib
import json
import math
import os
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO, Protocol, TypedDict, cast

from backend.config import DATA

ROOT = DATA / "datasets"
GOLD_CORE_FILE = ROOT / "russian.jsonl"
OUTPUT_FILE = ROOT / "ru_mega_chat_dataset_200mb.jsonl"
MIB = 1024 * 1024
SOURCES = (
    ("ZeroAgency/ru-big-russian-dataset", "train"),
    ("d0rj/ru-instruct", "train"),
    ("Den4ikAI/russian_instructions", "train"),
)
SYSTEM = "Ты полезный, точный и дружелюбный ИИ-ассистент. Отвечай на русском языке."
ALIASES = {"human": "user", "gpt": "assistant", "bot": "assistant"}


class Message(TypedDict):
    role: str
    content: str


def text_field(row: Mapping[str, object], *keys: str) -> str:
    for key in keys:
        value = row.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().replace("\r\n", "\n").replace("\r", "\n")
    return ""


def normalize_messages(row: object) -> list[Message]:
    if not isinstance(row, dict):
        return []
    data = cast(dict[str, object], row)
    for key in ("messages", "conversations", "conversation", "dialogue"):
        raw = data.get(key)
        if not isinstance(raw, list) or not raw:
            continue
        result: list[Message] = []
        for index, turn in enumerate(cast(list[object], raw)):
            if key == "dialogue" and isinstance(turn, str):
                role = "assistant" if index % 2 else "user"
                content = turn.strip()
            elif isinstance(turn, dict):
                item = cast(dict[str, object], turn)
                role = text_field(item, "role", "from").lower()
                content = text_field(item, "content", "value")
            else:
                return []
            if not content:
                return []
            result.append({"role": ALIASES.get(role, role), "content": content})
        return result

    question = text_field(data, "instruction", "prompt", "question")
    answer = text_field(data, "output", "response", "answer")
    if not question or not answer:
        return []
    context = text_field(data, "input", "context")
    if context:
        question += "\n\nКонтекст: " + context
    return [
        {"role": "system", "content": text_field(data, "system") or SYSTEM},
        {"role": "user", "content": question},
        {"role": "assistant", "content": answer},
    ]


def is_valid_dialogue(messages: list[Message], *, trusted: bool = False) -> bool:
    """Системная подсказка не должна влиять на определение языка диалога."""
    body = messages[1:] if messages and messages[0]["role"] == "system" else messages
    if len(body) < 2 or len(body) % 2:
        return False
    if any(m["role"] != ("assistant" if i % 2 else "user") for i, m in enumerate(body)):
        return False
    if sum(len(m["content"]) for m in messages) > 32_000:
        return False
    if any(
        not m["content"].strip() or "\x00" in m["content"] or "\ufffd" in m["content"]
        for m in messages
    ):
        return False
    try:
        for m in messages:
            m["content"].encode("utf-8")
    except UnicodeEncodeError:
        return False
    if trusted:
        return True
    text = "".join(m["content"] for m in body)
    if len(text) < 40:
        return False
    letters = sum(c.isalpha() for c in text)
    russian = sum("а" <= c <= "я" or c == "ё" for c in text.lower())
    return letters > 0 and russian >= 0.30 * letters


@dataclass
class Writer:
    stream: BinaryIO
    limit: int
    size: int = 0
    records: int = 0
    duplicates: int = 0
    rejected: int = 0
    overflow: int = 0
    seen: set[bytes] = field(default_factory=set[bytes])

    def add(self, messages: list[Message], copies: int = 1) -> None:
        # Игнорируем системную подсказку при сравнении одинаковых пар.
        body = [m["content"] for m in messages if m["role"] != "system"]
        digest = hashlib.sha256(json.dumps(body, ensure_ascii=False).encode()).digest()
        if digest in self.seen:
            self.duplicates += 1
            return
        line = (json.dumps({"messages": messages}, ensure_ascii=False) + "\n").encode()
        count = min(copies, (self.limit - self.size) // len(line))
        if count == 0:
            self.overflow += 1
            return
        self.seen.add(digest)
        for _ in range(count):
            self.stream.write(line)
            self.size += len(line)
            self.records += 1

    @property
    def full(self) -> bool:
        # Не сканируем миллионы строк ради последних байтов.
        return self.size == self.limit or (
            self.overflow >= 128 and self.size >= self.limit * 0.99
        )


def read_core(path: Path) -> Iterator[list[Message]]:
    with path.open("rb") as source:
        for number, line in enumerate(source, 1):
            if not line.strip():
                continue
            try:
                messages = normalize_messages(json.loads(line.decode("utf-8-sig")))
            except (UnicodeError, ValueError, RecursionError) as exc:
                raise ValueError(f"{path.name}, строка {number}: {exc}") from exc
            if not is_valid_dialogue(messages, trusted=True):
                raise ValueError(f"{path.name}, строка {number}: некорректный диалог")
            yield messages


class DatasetProvider(Protocol):
    def load_dataset(
        self, path: str, *, split: str, streaming: bool
    ) -> Iterable[object]: ...


def append_sources(writer: Writer) -> None:
    from tqdm import tqdm

    # Локальная сборка не требует установки библиотек Hugging Face.
    provider = cast(DatasetProvider, import_module("datasets"))
    with tqdm(
        total=writer.limit,
        initial=writer.size,
        unit="B",
        unit_scale=True,
        unit_divisor=1024,
        desc="Сборка",
        disable=None,
    ) as progress:
        for repo, split in SOURCES:
            if writer.full:
                break
            print(f"Источник: {repo}", flush=True)
            try:
                rows = iter(provider.load_dataset(repo, split=split, streaming=True))
            except Exception as exc:
                print(f"Не удалось открыть {repo}: {exc}", file=sys.stderr)
                continue
            while not writer.full:
                try:
                    row = next(rows)
                except StopIteration:
                    break
                except Exception as exc:
                    print(f"Ошибка чтения {repo}: {exc}", file=sys.stderr)
                    break
                messages = normalize_messages(row)
                if not is_valid_dialogue(messages):
                    writer.rejected += 1
                    continue
                previous = writer.size
                writer.add(messages)
                progress.update(writer.size - previous)


def build(
    core: Path,
    output: Path,
    limit: int,
    repeats: int,
    local: bool,
    overwrite: bool = False,
) -> None:
    if limit < 1 or repeats < 1:
        raise ValueError("Лимит и число повторов должны быть положительными.")
    if output.resolve() in (
        core.resolve(),
        GOLD_CORE_FILE.resolve(),
        Path(__file__).resolve(),
    ):
        raise ValueError("Выходной файл совпадает с исходным файлом.")
    if output.exists() and not overwrite:
        raise FileExistsError(
            f"{output} уже существует. Укажите другой --output или --overwrite."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as folder:
        temp = Path(folder) / "dataset.jsonl"
        with temp.open("wb") as stream:
            writer = Writer(stream, limit)
            for messages in read_core(core):
                writer.add(messages, repeats)
            if not writer.records:
                raise ValueError("Ядро пусто или лимит слишком мал для диалога.")
            print(f"Локальное ядро: {writer.records} записей с повторами.", flush=True)
            if not local and not writer.full:
                append_sources(writer)
                if not writer.full:
                    raise RuntimeError(
                        f"Источники исчерпаны или недоступны. Собрано {writer.size:,} из {limit:,} байт. "
                        "Результат не опубликован. Проверьте сеть или уменьшите --target-mb."
                    )
            stream.flush()
            os.fsync(stream.fileno())
        if temp.stat().st_size != writer.size:
            raise OSError("Размер записанного файла не совпадает со счётчиком.")
        if overwrite:
            temp.replace(output)
        else:
            # Публикация без перезаписи даже при одновременном запуске двух сборок.
            os.link(temp, output)
    print(
        f"Файл: {output}\nДиалогов: {writer.records:,}, уникальных: {len(writer.seen):,}. "
        f"Размер: {writer.size:,} байт ({writer.size / MIB:.3f} МиБ).\n"
        f"Дубликатов: {writer.duplicates:,}, отфильтровано: {writer.rejected:,}, "
        f"не поместилось: {writer.overflow:,}."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--core", type=Path, default=GOLD_CORE_FILE, help="Исходный JSONL"
    )
    parser.add_argument("--output", type=Path, help="Путь результата")
    parser.add_argument(
        "--target-mb", type=float, default=200, help="Верхняя граница в МиБ"
    )
    parser.add_argument(
        "--core-repeat", type=int, default=3, help="Вес локального ядра, по умолчанию 3"
    )
    parser.add_argument(
        "--local-only", action="store_true", help="Только локальное ядро, без сети"
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Заменить результат после успешной сборки",
    )
    args = parser.parse_args()
    if not math.isfinite(args.target_mb * MIB) or args.target_mb <= 0:
        parser.error("--target-mb должен быть положительным конечным числом")
    default_output = OUTPUT_FILE
    if args.local_only:
        default_output = ROOT / "ru_core_chat.jsonl"
    elif args.target_mb != 200:
        default_output = ROOT / f"ru_mega_chat_dataset_{args.target_mb:g}mb.jsonl"
    output = args.output or default_output
    try:
        build(
            args.core,
            output,
            int(args.target_mb * MIB),
            args.core_repeat,
            args.local_only,
            args.overwrite,
        )
    except KeyboardInterrupt:
        print("Сборка прервана.", file=sys.stderr)
        return 130
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
