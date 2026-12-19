"""Совместимость с предыдущими весами. Модель загружается по первому запросу."""

import asyncio
import threading
from functools import lru_cache

from backend.config import MODEL, Provider, tr
from backend.training.dataset import escape_tags

lock = threading.Lock()


def require_model():
    if not MODEL.is_file():
        raise ValueError(
            tr(
                "Сначала обучите DUSHESS-AI в Студии или подключите другую модель. Команды /calc и /find работают без весов.",
                "Train DUSHESS-AI in Studio or connect another model. /calc and /find work without model weights.",
            )
        )


@lru_cache(maxsize=1)
def load(stamp):
    import torch

    from backend.training.engine import (
        MiniGPT,
        SimpleTokenizer,
        device,
        read_checkpoint,
    )

    ck = read_checkpoint(MODEL)
    tok = SimpleTokenizer()
    tok.token2int = ck["token2int"]
    tok.int2token = ck["int2token"]
    tok.vocab_size = ck["vocab_size"]
    net = MiniGPT(
        tok.vocab_size,
        ck["d_model"],
        ck["n_heads"],
        ck["num_layers"],
        ck["max_seq_len"],
    )
    net.load_state_dict(ck["state_dict"])
    if device.type == "cpu":
        torch.set_num_threads(min(4, torch.get_num_threads()))
    return net.to(device).eval(), tok, ck.get("qa_mode", True)


def generate(p: Provider, messages, stop):
    import torch

    from backend.training.engine import device

    with lock, torch.inference_mode():
        model, tok, qa = load(MODEL.stat().st_mtime_ns)
        prompt = ""
        for m in messages:
            t = escape_tags(m["content"])
            if qa and m["role"] == "user":
                t = f"<USER> {t} <BOT>"
            if qa and m["role"] == "assistant":
                t = f" {t} <END>\n"
            prompt += t
        ids = tok.encode(prompt)
        result = []
        for _ in range(min(p.limit, 1024)):
            if stop.is_set():
                break
            x = torch.tensor([ids[-model.max_seq_len :]], device=device)
            scores = model(x, last=True)[0, -1].clone()
            scores[:3] = -torch.inf
            if not qa or not result:
                scores[3] = -torch.inf
            for idx in set(result[-32:]):
                if tok.int2token[idx].isalnum():
                    scores[idx] -= p.penalty
            for i in range(len(result) - 4):
                if result[i : i + 4] == result[-4:]:
                    scores[result[i + 4]] = -torch.inf
            v, k = torch.topk(scores, min(p.top_k, len(scores)))
            if not torch.isfinite(v[0]):
                break
            probs = (v / max(p.temp, 0.01)).softmax(0)
            probs[probs.cumsum(0) - probs >= p.top_p] = 0
            idx = (
                int(k[torch.multinomial(probs, 1)].item())
                if p.temp
                else int(k[0].item())
            )
            if idx == 3:
                break
            ids.append(idx)
            result.append(idx)
            yield tok.int2token[idx]


async def stream(p, messages):
    require_model()
    stop = threading.Event()
    q = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def run():
        try:
            for text in generate(p, messages, stop):
                loop.call_soon_threadsafe(q.put_nowait, text)
        except Exception as exc:
            loop.call_soon_threadsafe(q.put_nowait, exc)
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        while (text := await q.get()) is not None:
            if isinstance(text, Exception):
                raise text
            yield text
    finally:
        stop.set()
        await asyncio.shield(task)
