"""Последовательные уроки с проверкой примеров до записи на диск."""

import asyncio
import json
import re
import time
import unicodedata
from dataclasses import dataclass

from backend import store
from backend.config import MODEL, Provider, tr
from backend.providers.registry import base
from backend.training import teacher as protocol

GENERATORS = ("self", "coach", "distill")
WEIGHTS = ("local", "mini")


@dataclass(frozen=True)
class Course:
    teacher: Provider
    student: Provider | None
    mode: str
    bootstrap: bool

    @property
    def solo(self):
        return self.student is None or self.bootstrap


def plan(j):
    providers = {p.id: p for p in store.settings().providers}
    if not 1 <= j.count <= (50 if j.source == "distill" else 500):
        raise ValueError(tr("Проверьте количество примеров.", "Check sample count."))
    if not j.query.strip() or len(j.query) > 8000:
        raise ValueError(
            tr(
                "Нужна инструкция длиной до 8000 символов.",
                "Enter instructions of up to 8000 characters.",
            )
        )
    teacher = providers.get(j.teacher)
    if not teacher or teacher.kind == "mini" or not teacher.model.strip():
        raise ValueError(tr("Настройте модель учителя.", "Configure a teacher model."))
    if teacher.kind != "local":
        base(teacher)
    if j.teacher_model.strip():
        if teacher.kind == "local":
            raise ValueError("API")
        teacher = teacher.model_copy(update={"model": j.teacher_model.strip()})
    if j.source == "coach" and teacher.kind == "local":
        raise ValueError(
            tr(
                "Для обучения через API нужен подключённый учитель.",
                "Choose an API teacher.",
            )
        )
    student = providers.get(j.student)
    same_model = (
        student
        and student.url.rstrip("/") == teacher.url.rstrip("/")
        and teacher.model.strip() == student.model.strip()
    )
    if j.source == "self" or (j.source == "distill" and same_model):
        if j.finetune:
            raise ValueError(
                tr(
                    "Сначала создайте датасет, затем выберите ученика.",
                    "Generate a dataset first, then choose a student.",
                )
            )
        return Course(teacher, None, "self", False)
    if not student or not student.model.strip() or same_model:
        raise ValueError(
            tr("Выберите отдельного ученика.", "Choose a separate student.")
        )
    if student.kind not in WEIGHTS:
        base(student)
    if j.source == "distill" and student.kind not in (
        *WEIGHTS,
        "ollama",
        "llama",
        "lmstudio",
        "localai",
    ):
        raise ValueError(
            tr(
                "Для внешнего ученика используйте «Обучение по API».",
                "Choose API training for external students.",
            )
        )
    if j.finetune and (
        student.kind not in WEIGHTS or j.lora != (student.kind == "local")
    ):
        raise ValueError(
            tr(
                "Локально обучаются DUSHESS-AI и адаптер Qwen.",
                "Local training supports DUSHESS-AI and Qwen adapters.",
            )
        )
    bootstrap = j.source == "coach" and student.kind == "mini" and not MODEL.is_file()
    if bootstrap and not j.finetune:
        raise ValueError(
            tr(
                "У DUSHESS-AI ещё нет весов. Включите обучение.",
                "Enable training to initialize DUSHESS-AI.",
            )
        )
    return Course(teacher, student, j.source, bootstrap)


def fingerprint(text):
    # Различаем операции и единицы измерения в задачах, например 2+3 и 2−3.
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    parts = re.findall(r"\w+|[^\w\s]", normalized.strip().rstrip(".?!"))
    return " ".join(parts) or normalized.strip()


def check_text(s):
    if (
        not isinstance(s, str)
        or not s.strip()
        or len(s) > 32000
        or "\x00" in s
        or "\ufffd" in s
        or re.search(r"[\ud800-\udfff]", s)
    ):
        raise protocol.InvalidSample(
            tr(
                "Пустой, повреждённый или слишком длинный текст.",
                "Empty, corrupt or oversized text.",
            )
        )
    return s.strip()


async def run(j, course, *, state, collect, log, suspended, dataset):
    teacher, student = course.teacher, course.student
    local = teacher.kind == "local"
    name = f"{course.mode}-{time.time_ns()}.jsonl"
    state.update(
        phase=course.mode,
        mode=course.mode,
        total=j.count,
        completed=0,
        attempted=0,
        accepted=0,
        skipped=0,
        calls=0,
        budget=(2 if course.solo else 3) * j.count,
        teacher=teacher.model,
        student=student.model if student else "",
        bootstrap=course.bootstrap,
    )
    seen = set()
    recent = []
    last_error = ""
    previous = ""
    score_sum = 0

    async def ask(model, stage, content, system):
        await suspended.wait()
        state.update(stage=stage, calls=state["calls"] + 1)
        reply = await asyncio.wait_for(
            collect(model, [dict(role="user", content=content)], system), timeout=300
        )
        await suspended.wait()
        return check_text(reply)

    for index in range(j.count):
        await suspended.wait()
        state.update(attempted=index + 1)
        target = student.model if not course.solo else tr("самопроверка", "self-review")
        log(f"[{index + 1}/{j.count}] {teacher.model} → {target}")
        prompt = j.query.strip() + f"\n#{index + 1} / {j.count}"
        if recent:
            prompt += (
                tr("\nНе повторяй вопросы: ", "\nAvoid these questions: ")
                + json.dumps(recent[-10:], ensure_ascii=False)[-1800:]
            )
        if course.mode == "coach" and previous:
            prompt += (
                tr(
                    "\nУчитывай предыдущий разбор при выборе следующей задачи: ",
                    "\nUse this previous review to plan the next exercise: ",
                )
                + previous
            )
        try:
            example = await ask(teacher, "example", prompt, protocol.EXAMPLE_JSON)
            data = protocol.decode(example, review=False, local=local)
            q, ref = check_text(data["question"]), check_text(data["answer"])
            key = fingerprint(q)
            if key in seen:
                raise protocol.InvalidSample(
                    tr("Повтор вопроса.", "Duplicate question.")
                )
            seen.add(key)
            recent.append(q[:240])
            if course.solo:
                result = ref
            else:
                system = student.system
                if course.mode == "coach" and previous:
                    system += (
                        "\n"
                        + tr(
                            "Учти разбор предыдущего задания: ",
                            "Apply feedback from the previous exercise: ",
                        )
                        + previous
                    )
                result = await ask(student, "student", q, system)
            if course.solo:
                content, instruction = protocol.self_review(local, q, ref, j.query)
            else:
                content, instruction = protocol.review_request(local, q, ref, result)
                if course.mode == "coach":
                    content = (
                        tr("Критерии урока: ", "Lesson criteria: ")
                        + j.query
                        + "\n"
                        + content
                    )
            assessment = await ask(teacher, "review", content, instruction)
            review = protocol.decode(assessment, review=True, local=local)
            answer, critique = (
                check_text(review["answer"]),
                check_text(review["critique"]),
            )
            score = review["score"]
            previous = critique[:800]
            if score < j.min_score:
                raise protocol.InvalidSample(
                    tr("Оценка ниже порога", "Score below threshold")
                    + f" · {score:g} < {j.min_score}"
                )
        except protocol.InvalidSample as exc:
            last_error = str(exc)
            state.update(skipped=state["skipped"] + 1)
            log(f"[{index + 1}/{j.count}] {last_error}", "33")
            continue
        row = dict(
            question=q,
            answer=answer,
            score=score,
            critique=critique,
            teacher_model=teacher.model,
            mode=course.mode,
        )
        if student and not course.bootstrap:
            row["student_model"] = student.model
        if course.solo:
            row["draft"] = result
        else:
            row["student"] = result
        if course.mode == "coach":
            row["reference"] = ref
        with dataset(name).open(
            "a" if state["accepted"] else "x", encoding="utf-8"
        ) as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        score_sum += score
        accepted = state["accepted"] + 1
        state.update(
            accepted=accepted,
            completed=accepted,
            file=name,
            average_score=round(score_sum / accepted, 2),
            stage="saved",
            last_pair=dict(
                question=q[:280],
                answer=answer[:420],
                critique=critique[:280],
                score=score,
            ),
        )
        log(f"{score:g}/100 · {q[:140]}", "32")
        store.put("last_job", state)
    if not state["accepted"]:
        raise ValueError(
            last_error or tr("Нет пригодных примеров.", "No usable examples.")
        )
    await suspended.wait()
    return name
