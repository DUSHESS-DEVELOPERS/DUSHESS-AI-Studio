import re
from types import SimpleNamespace as Turn

from backend.config import tr


def fact_label(key: str) -> str:
    names = {
        "имя": "name",
        "город": "city",
        "возраст": "age",
        "любимый цвет": "favorite color",
        "заметка": "note",
    }
    return tr(key, names.get(key, key))


def parse_fact(text: str) -> tuple[str, str] | None:
    if "?" in text or "\n" in text:
        return None
    clean = text.strip().rstrip(".!").strip()
    explicit = re.match(r"(?:remember|запомни)(?:,?\s+что)?[\s,:]+", clean, re.I)
    if explicit:
        clean = clean[explicit.end() :].strip()
    english = re.fullmatch(r"(?:my name is|call me)\s+([^,;.!?]{1,60})", clean, re.I)
    if english:
        return "имя", english[1].strip()
    patterns = {
        "имя": r"(?:(?:привет|здравствуй)[,!]?\s+)?(?:меня зовут|мо[её] имя|зови меня)\s*[-—:]?\s+([^\d,;.!?]{1,60})",
        "город": r"я живу в\s+([^,;.!?]{1,80})",
        "возраст": r"мне\s+(\d{1,3})\s+(?:год|года|лет)",
        "любимый цвет": r"мой любимый цвет\s*[-—:]?\s+(.{1,60})",
    }
    for key, pattern in patterns.items():
        match = re.fullmatch(pattern, clean, re.I)
        if match:
            return key, match[1].strip()
    if explicit:
        pair = re.fullmatch(r"([^:=]{1,60})\s*[:=]\s*(.{1,500})", clean)
        if pair and pair[1].strip() and pair[2].strip():
            return pair[1].strip().casefold(), pair[2].strip()
        if clean:
            return "заметка", clean
    return None


def recall(question: str, facts: dict[str, str], history: list[Turn]) -> str | None:
    query = question.casefold().strip().rstrip("?!., ").replace("ё", "е")
    if re.fullmatch(
        r"что я (?:только что |до этого |ранее )?(?:писал|написал|сказал|спросил)а?(?: до этого| ранее)?|мое последнее сообщение",
        query,
    ):
        return history[-1].question if history else "Это первое сообщение в диалоге."
    if query in {
        "мое первое сообщение",
        "что я написал первым",
        "с чего начался наш разговор",
    }:
        return history[0].question if history else "Это первое сообщение в диалоге."
    if query in {"what is my name", "what's my name", "do you know my name"}:
        return (
            f"Your name is {facts['имя']}."
            if "имя" in facts
            else "I don't know your name yet."
        )
    if query in {
        "what do you remember",
        "what do you know about me",
        "memory",
        "что ты обо мне знаешь",
        "что ты помнишь",
        "что ты помнишь обо мне",
        "память",
    }:
        return "\n".join(f"{fact_label(k)} — {v}" for k, v in facts.items()) or tr(
            "Пока ничего не записано.", "No facts saved yet."
        )
    for pattern, key, template in (
        (
            r"как меня зовут|как(?:ое)? мое имя|ты помнишь мое имя|помнишь,? как меня зовут",
            "имя",
            "Вас зовут {}.",
        ),
        (r"где я живу|в каком городе я живу", "город", "Вы живёте в {}."),
        (r"сколько мне лет|какой у меня возраст", "возраст", "Ваш возраст — {}."),
        (
            r"какой мой любимый цвет|какой цвет я люблю",
            "любимый цвет",
            "Ваш любимый цвет — {}.",
        ),
    ):
        if re.fullmatch(pattern, query):
            return (
                template.format(facts[key])
                if key in facts
                else "Пока не знаю. Расскажите мне об этом."
            )
    if query.startswith(("напомни ", "напомни:", "вспомни ", "recall ", "recall:")):
        name = re.sub(r"^(?:напомни|вспомни|recall)[\s:]+", "", query)
        return next(
            (
                v
                for k, v in facts.items()
                if name in (k.replace("ё", "е"), fact_label(k))
            ),
            tr("Такой записи пока нет.", "No matching fact."),
        )
    return None
