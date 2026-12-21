"""Обучение адаптера без изменения весов базовой модели."""

import math
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from backend import store
from backend.config import DATA
from backend.training.builder import normalize_messages
from backend.training.dataset import rows
from backend.training.studio import adapter_path, dataset


def pairs(job):
    if job.source == "feedback":
        yield from ((r["question"], r["answer"]) for r in store.lessons())
        return
    if job.source != "file":
        raise ValueError("JSON / JSONL")
    f = dataset(job.file)
    if f.suffix.lower() not in (".json", ".jsonl"):
        raise ValueError("JSON / JSONL")
    with f.open("rb") as stream:
        for where, row in rows(stream, f.suffix.lower() == ".jsonl"):
            data = normalize_messages(row)
            if not data:
                raise ValueError(where + " · Q&A")
            if data[0]["role"] == "system":
                data = data[1:]
            if not data or len(data) % 2:
                raise ValueError(where)
            for q, a in zip(data[::2], data[1::2]):
                if (q["role"], a["role"]) != ("user", "assistant"):
                    raise ValueError(where)
                yield q["content"], a["content"]


def fit(job, pipe):
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model

    from backend.providers.local import load

    samples = list(pairs(job))
    if not samples:
        raise ValueError("Q&A")
    n = len(samples) // 10 if job.validate_set else 0
    train, valid = samples[: len(samples) - n], samples[len(samples) - n :]
    total = job.epochs * len(train)
    step = 0
    epoch = 0
    curve = []
    last_report = 0.0
    metrics: dict[str, object] = dict(
        samples=len(samples), has_validation=bool(valid), base_adapter=job.base_adapter
    )

    def report(phase, **updates):
        nonlocal last_report
        metrics.update(updates)
        pipe.send(
            dict(
                phase=phase,
                completed=step,
                total=total,
                epoch=epoch,
                curve=curve,
                **metrics,
            )
        )
        last_report = time.monotonic()

    def cancelled(phase):
        paused = False
        while paused or pipe.poll():
            op = pipe.recv()
            if op == "stop":
                report("stopped")
                return True
            if op == "pause":
                paused = True
                report("paused")
            elif op == "resume":
                paused = False
                report(phase)
        return False

    report("setup")
    if cancelled("setup"):
        return
    net, tok = load()
    if job.base_adapter:
        net = PeftModel.from_pretrained(
            net,
            adapter_path(job.base_adapter),
            is_trainable=True,
            local_files_only=True,
        )
    else:
        net = get_peft_model(
            net,
            LoraConfig(
                task_type="CAUSAL_LM",
                r=4,
                lora_alpha=8,
                target_modules=["q_proj", "v_proj"],
            ),
        )
    net.config.use_cache = False
    metrics["device"] = net.device.type
    params = [p for p in net.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=job.rate)

    def forward(q, a):
        prefix = tok.apply_chat_template(
            [dict(role="user", content=q)], add_generation_prompt=True, tokenize=False
        )
        tokens = tok.encode(prefix, add_special_tokens=False)
        answer = tok.encode(a, add_special_tokens=False)
        # Не учим модель завершать ответ в точке обрезки по длине контекста.
        limit = max(job.width // 2, job.width - len(answer) - 1)
        x = tokens[-limit:]
        y = (answer + [tok.eos_token_id])[: job.width - len(x)]
        ids = torch.tensor([x + y], device=net.device)
        labels = ids.clone()
        labels[:, : len(x)] = -100
        out = net(input_ids=ids, labels=labels)
        if not torch.isfinite(out.loss):
            raise ValueError("NaN")
        # Оценка по предсказанию следующего токена только на участке ответа.
        with torch.no_grad():
            guess = out.logits[0, len(x) - 1 : -1].argmax(dim=-1)
            correct = (guess == ids[0, len(x) :]).sum().item()
        return out.loss, correct, len(y)

    def evaluate():
        net.eval()
        report("valid")
        weighted = size = 0
        with torch.no_grad():
            for pair in valid:
                if cancelled("valid"):
                    return None
                loss, _, length = forward(*pair)
                weighted += loss.item() * length
                size += length
        return weighted / size

    best = evaluate() if valid else math.inf
    if best is None:
        return
    if valid:
        metrics["baseline"] = best
        curve.append((0, None, None, best))
    root = DATA / "models" / "adapters"
    root.mkdir(exist_ok=True)
    name = "lora-" + str(time.time_ns())
    smoothed = None
    stale = 0
    with TemporaryDirectory(dir=root, prefix=".candidate-") as tmp:
        checkpoint = Path(tmp) / "weights"
        for epoch in range(1, job.epochs + 1):
            net.train()
            running = correct = size = 0
            report("train", validation=None)
            for pair in train:
                if cancelled("train"):
                    return
                optimizer.zero_grad(set_to_none=True)
                value, hits, length = forward(*pair)
                value.backward()
                torch.nn.utils.clip_grad_norm_(params, 1.0, error_if_nonfinite=True)
                optimizer.step()
                step += 1
                raw = value.item()
                running += raw * length
                correct += hits
                size += length
                smoothed = raw if smoothed is None else 0.9 * smoothed + 0.1 * raw
                metrics.update(loss=raw, accuracy=correct / size)
                curve.append((step, raw, smoothed, None))
                del curve[:-249]
                if time.monotonic() - last_report >= 0.2:
                    report("train")
            score = evaluate() if valid else running / size
            if score is None:
                return
            if valid:
                curve.append((step, None, None, score))
                metrics["validation"] = score
            if score < best:
                if cancelled("publishing"):
                    return
                net.save_pretrained(str(checkpoint), safe_serialization=True)
                best = score
                metrics.update(best_epoch=epoch, best_loss=best)
                stale = 0
            else:
                stale += 1
                if valid and stale >= 3 and epoch < job.epochs:
                    break
        if cancelled("publishing"):
            return
        if not checkpoint.exists():
            return report("retained")
        checkpoint.rename(root / name)
        report("early" if epoch < job.epochs else "done", adapter=name)
