import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass(frozen=True)
class Entry:
    prompt: str
    answer: str
    source: str
    terms: frozenset[str]


IGNORE = set(
    """
    как что это такое по когда для на или и объясни расскажи про правило правила
    в мне пожалуйста примеры приведи пример слова словах об о чем разница между
    is how what when why a an the in on to of do does are explain give examples
    me and or for between difference please use should english vs
""".split()
)


def terms(text: str) -> frozenset[str]:
    return frozenset(
        word[:6] if re.fullmatch("[а-я]{7,}", word) else word
        for word in re.findall(r"\w+", text.casefold().replace("ё", "е"))
        if word not in IGNORE
    )


@lru_cache(maxsize=4)
def read_guide(path: Path, version: int) -> tuple[Entry, ...]:
    entries: list[Entry] = []
    invalid = 0
    with path.open("rb") as stream:
        for n, line in enumerate(stream, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line.decode("utf-8-sig"))
            except ValueError, RecursionError:
                invalid += 1
                continue
            if not isinstance(row, dict):
                continue
            prompt, answer = row.get("instruction"), row.get("output")
            if isinstance(prompt, str) and isinstance(answer, str) and answer.strip():
                entries.append(
                    Entry(prompt, answer.strip(), f"{path.name} · {n}", terms(prompt))
                )
    if invalid:
        logging.getLogger(__name__).warning(
            "%s: пропущено повреждённых строк — %d", path.name, invalid
        )
    return tuple(entries)


def lookup(question: str, folder: Path) -> Entry | None:
    if len(question) > 500 or question.startswith("/"):
        return None
    query = terms(question)
    if not query:
        return None
    ranked: list[tuple[float, Entry]] = []
    for filename in ("russian.jsonl", "english.jsonl"):
        path = folder / filename
        if not path.is_file() or path.is_symlink():
            continue
        try:
            entries = read_guide(path, path.stat().st_mtime_ns)
        except OSError:
            logging.getLogger(__name__).warning("Справочник %s недоступен", filename)
            continue
        for entry in entries:
            if question.casefold().rstrip("?.!") == entry.prompt.casefold().rstrip(
                "?.!"
            ):
                return entry
            hits = len(query & entry.terms)
            if hits >= 2 and hits / len(query) >= 0.65:
                ranked.append(
                    (hits / len(query) + 0.2 * hits / len(entry.terms), entry)
                )
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    if not ranked or (len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.12):
        return None
    return ranked[0][1]


def fragment(text: str) -> bool:
    words = re.findall(r"\w+", text.casefold())
    if not words or text.count("(") != text.count(")"):
        return True
    if words[-1] in {
        "и",
        "или",
        "что",
        "чтобы",
        "в",
        "на",
        "для",
        "с",
        "а",
        "но",
        "and",
        "the",
        "of",
        "to",
    }:
        return True
    connectors = {
        "и",
        "или",
        "что",
        "чтобы",
        "в",
        "на",
        "для",
        "с",
        "а",
        "но",
        "and",
        "the",
        "of",
        "to",
    }
    if len(words) >= 3 and sum(w in connectors for w in words) >= len(words) - 1:
        return True
    if len(words) >= 8 and len(set(words)) < len(words) / 2:
        return True
    return bool(re.search(r"(.{5,40})\1\1", text, re.S))


def follow_up(question: str, result: str) -> str | None:
    if not re.fullmatch(r"-?\d+(?:\.\d+)?", result):
        return None
    match = re.fullmatch(
        r"(?:а\s+)?(?:(?:теперь|затем|then)\s+)?(умножь на|раздели на|прибавь|вычти|multiply by|divide by|add|subtract)\s+(-?\d+(?:[.,]\d+)?)",
        question.casefold().rstrip("?.!"),
    )
    if not match:
        return None
    op = {
        "умножь на": "*",
        "раздели на": "/",
        "прибавь": "+",
        "вычти": "-",
        "multiply by": "*",
        "divide by": "/",
        "add": "+",
        "subtract": "-",
    }[match[1]]
    return f"({result}) {op} ({match[2]})"
