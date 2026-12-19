"""Получение официальных файлов модели без доступа к перепискам."""

import hashlib
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

FILES = {
    "config.json": "18e18afcaccafade98daf13a54092927904649e1dd4eba8299ab717d5d94ff45",
    "generation_config.json": "e558847a8b4402616f1273797b015104dc266fe4b520056fca88823ba8f8ebe6",
    "LICENSE": "832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e",
    "model.safetensors": "fdf756fa7fcbe7404d5c60e26bff1a0c8b8aa1f72ced49e7dd0210fe288fb7fe",
    "tokenizer.json": "c0382117ea329cdf097041132f6d735924b697924d6f6fc3945713e96ce87539",
    "tokenizer_config.json": "5b5d4f65d0acd3b2d56a35b56d374a36cbc1c8fa5cf3b3febbbfabf22f359583",
}
BASE = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct/resolve/main/"
data = Path(os.environ.get("DUSHESS_DATA", Path(__file__).resolve().parent / "data"))
target = data / "models/Qwen2.5-0.5B-Instruct"


def matches(path, expected):
    if not path.is_file():
        return False
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest() == expected


if __name__ == "__main__":
    target.mkdir(parents=True, exist_ok=True)
    for filename, sha in sorted(
        FILES.items(), key=lambda item: item[0] == "model.safetensors"
    ):
        dst = target / filename
        if matches(dst, sha):
            continue
        if dst.exists():
            sys.exit(
                "Уже есть файл с другой контрольной суммой. Сохраните его отдельно: "
                + filename
            )
        print("Загрузка", filename, flush=True)
        with tempfile.TemporaryDirectory(dir=target) as td:
            tmp = Path(td) / filename
            with (
                urllib.request.urlopen(BASE + filename, timeout=100) as response,
                tmp.open("xb") as stream,
            ):
                shutil.copyfileobj(response, stream)
            if not matches(tmp, sha):
                sys.exit("Контрольная сумма не совпала. Загрузка отменена: " + filename)
            if os.name == "nt":
                tmp.rename(dst)
            else:
                dst.hardlink_to(tmp)
    print("Qwen готова к работе. Перезапустите приложение.")
