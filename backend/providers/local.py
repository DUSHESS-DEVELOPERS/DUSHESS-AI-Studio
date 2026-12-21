"""Локальная генерация через Transformers. Веса и токенизатор читаются только с диска."""

import asyncio
import os
import threading
from functools import lru_cache
from typing import cast

from backend.config import DATA, tr

folder = DATA / "models" / "Qwen2.5-0.5B-Instruct"
mutex = threading.Lock()


def available():
    def present(name):
        path = folder / name
        return path.is_file() and path.stat().st_size > 0

    return (
        present("model.safetensors")
        and present("config.json")
        and (
            present("tokenizer.json")
            or (present("vocab.json") and present("merges.txt"))
        )
    )


def require_model():
    if not available():
        raise ValueError(
            tr(
                f"Нет полного комплекта Qwen. Проверьте веса, конфигурацию и токенизатор в models/{folder.name}.",
                f"Qwen is incomplete. Check the weights, config and tokenizer in models/{folder.name}.",
            )
        )


@lru_cache(maxsize=1)
def load(adapter=""):
    require_model()
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    os.environ["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"
    os.environ["TOKENIZERS_PARALLELISM"] = "false"
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from transformers.utils import logging

    logging.disable_progress_bar()

    device = "cuda" if torch.cuda.is_available() else "cpu"
    torch.set_num_threads(min(5, torch.get_num_threads()))
    tok = AutoTokenizer.from_pretrained(
        folder, local_files_only=True, trust_remote_code=False
    )
    net = AutoModelForCausalLM.from_pretrained(
        folder,
        local_files_only=True,
        trust_remote_code=False,
        use_safetensors=True,
        dtype=torch.float16 if device == "cuda" else torch.float32,
    )
    if adapter:
        from peft import PeftModel

        net = PeftModel.from_pretrained(
            net, DATA / "models" / "adapters" / adapter, local_files_only=True
        )
    return cast(torch.nn.Module, net).to(device).eval(), tok


async def stream(p, messages, system):
    require_model()
    stop = threading.Event()
    q = asyncio.Queue()
    loop = asyncio.get_running_loop()

    def push(text):
        if not loop.is_closed():
            loop.call_soon_threadsafe(q.put_nowait, text)

    def run():
        try:
            with mutex:
                if stop.is_set():
                    return
                import torch
                from transformers import StoppingCriteria, TextStreamer

                from backend.store import get

                net, tok = load(get("adapter", ""))
                if stop.is_set():
                    return

                class Writer(TextStreamer):
                    def on_finalized_text(self, text, stream_end=False):
                        if text:
                            push(text)

                class Stop(StoppingCriteria):
                    def __call__(self, input_ids, scores, **kwargs):
                        stopped = torch.full(
                            (input_ids.shape[0],),
                            stop.is_set(),
                            dtype=torch.bool,
                            device=input_ids.device,
                        )
                        return cast(torch.BoolTensor, stopped)

                instruction = (
                    "You are a helpful assistant. Respond in the language of the user. If unsure, say so.\n"
                    + system
                )
                inputs = [{"role": "system", "content": instruction}] + messages
                raw = tok.apply_chat_template(
                    inputs, add_generation_prompt=True, tokenize=False
                )
                tokens = tok.encode(raw, add_special_tokens=False)
                if len(tokens) > 4096:
                    tokens = tokens[:384] + tokens[-3712:]
                ids = torch.tensor([tokens], device=next(net.parameters()).device)
                opts = {"do_sample": p.temp > 0}
                if p.temp:
                    opts.update(temperature=p.temp, top_p=p.top_p, top_k=p.top_k)
                with torch.inference_mode():
                    generate = getattr(net, "generate", None)
                    if not callable(generate):
                        raise TypeError("Model cannot generate")
                    generate(
                        input_ids=ids,
                        attention_mask=torch.ones_like(ids),
                        max_new_tokens=min(2048, p.limit),
                        repetition_penalty=1 + p.penalty * 0.15,
                        stopping_criteria=[Stop()],
                        streamer=Writer(
                            tok, skip_prompt=True, skip_special_tokens=True
                        ),
                        **opts,
                    )
        except Exception as exc:
            push(exc)
        finally:
            push(None)

    task = asyncio.create_task(asyncio.to_thread(run))
    try:
        while (value := await q.get()) is not None:
            if isinstance(value, Exception):
                raise value
            yield value
    finally:
        stop.set()
        await asyncio.shield(task)
