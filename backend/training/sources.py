import json
import re
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import import_module
from itertools import islice
from pathlib import Path, PurePosixPath
from typing import Protocol, cast
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from backend.training.builder import normalize_messages
from backend.training.dataset import Corpus, prepare

MAX_BYTES = 32 * 1024 * 1024
MAX_FILES = 20
TEXT_TYPES = {
    ".txt",
    ".md",
    ".rst",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".cpp",
    ".h",
    ".cs",
    ".c",
    ".css",
    ".html",
    ".sql",
    ".swift",
    ".kt",
}
DATA_TYPES = {".json", ".jsonl"}
REPO = re.compile(r"[A-Za-z0-9_][\w.-]*/[A-Za-z0-9_][\w.-]*", re.ASCII)


def repository(value: str, github: bool) -> str:
    value = value.strip().rstrip("/")
    if "://" in value:
        url = urlsplit(value)
        host = "github.com" if github else "huggingface.co"
        if url.scheme != "https" or url.netloc.lower() != host:
            raise ValueError(f"Expected https://{host}/")
        value = url.path.strip("/")
        if not github:
            value = value.removeprefix("datasets/")
    if github:
        value = value.removesuffix(".git")
    if not REPO.fullmatch(value) or ".." in value:
        raise ValueError("Expected owner/repository")
    return value


class Provider(Protocol):
    def load_dataset(
        self, path: str, *, name: str | None, split: str, streaming: bool, token: bool
    ) -> Iterable[object]: ...


def huggingface(repo: str, config: str, split: str, limit: int) -> tuple[Corpus, int]:
    repo = repository(repo, False)
    if Path(repo).exists() or not 1 <= limit <= 50_000:
        raise ValueError("Invalid dataset or row limit")
    if not re.fullmatch(r"[\w.-]+", split):
        raise ValueError("Invalid split")
    provider = cast(Provider, import_module("datasets"))
    dataset = provider.load_dataset(
        repo, name=config.strip() or None, split=split, streaming=True, token=False
    )
    content = bytearray()
    skipped = 0
    for row in islice(dataset, limit):
        if not isinstance(row, dict):
            skipped += 1
            continue
        item = cast(dict[str, object], row)
        messages = normalize_messages(item)
        text = item.get("text") or item.get("content") or item.get("code")
        if messages:
            if messages[0]["role"] == "system":
                messages = messages[1:]
            if (
                not messages
                or len(messages) % 2
                or any(
                    msg["role"] != ("assistant" if i % 2 else "user")
                    for i, msg in enumerate(messages)
                )
            ):
                skipped += 1
                continue
            entry = {"messages": messages}
        elif isinstance(text, str) and text.strip():
            entry = {"text": text}
        else:
            skipped += 1
            continue
        content.extend((json.dumps(entry, ensure_ascii=False) + "\n").encode())
        if len(content) > MAX_BYTES:
            raise ValueError("Over 32 MiB. Reduce the row limit.")
    if not content:
        raise ValueError(
            "No supported rows. Expected messages, instruction/output, text or code."
        )
    return prepare(bytes(content), True), skipped


def _get(url: str, limit: int) -> bytes:
    request = Request(url, headers={"User-Agent": "DUSHESS-AI-local"})
    with urlopen(request, timeout=30) as response:
        data: bytes = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Download exceeds size limit")
    return data


@dataclass(frozen=True)
class Tree:
    repo: str
    sha: str
    files: tuple[str, ...]
    truncated: bool


def github_tree(repo: str, ref: str) -> Tree:
    repo = repository(repo, True)
    ref = ref.strip() or "HEAD"
    if not re.fullmatch(r"[\w./-]+", ref) or ".." in ref:
        raise ValueError("Invalid Git reference")
    base = f"https://api.github.com/repos/{repo}"
    commit: dict[str, object] = json.loads(
        _get(f"{base}/commits/{quote(ref, safe='')}?per_page=1", 8 * 1024 * 1024)
    )
    sha = str(commit["sha"])
    if not re.fullmatch("[0-9a-f]{40,64}", sha):
        raise ValueError("Invalid commit")
    url = f"{base}/git/trees/{sha}?recursive=1"
    tree: dict[str, object] = json.loads(_get(url, 16 * 1024 * 1024))
    blobs = cast(list[dict[str, object]], tree["tree"])
    files: list[str] = []
    for blob in blobs:
        path = str(blob["path"])
        name = PurePosixPath(path)
        if (
            blob.get("type") == "blob"
            and blob.get("mode") in ("100644", "100755")
            and name.suffix.lower() in TEXT_TYPES | DATA_TYPES
            and not any(
                p.startswith(".") or p in ("node_modules", "vendor", "dist")
                for p in name.parts
            )
            and not path.endswith((".min.js", ".min.css"))
        ):
            files.append(path)
    return Tree(repo, sha, tuple(sorted(files)), bool(tree.get("truncated")))


def github_files(tree: Tree, names: list[str]) -> Corpus:
    if not 1 <= len(names) <= MAX_FILES or not set(names).issubset(tree.files):
        raise ValueError("Select 1–20 files from this repository")
    raw = bytearray()
    for path in names:
        content = _get(
            f"https://raw.githubusercontent.com/{tree.repo}/{tree.sha}/{quote(path)}",
            MAX_BYTES - len(raw),
        )
        text = content.decode("utf-8-sig")
        if "\x00" in text or text.startswith("version https://git-lfs.github.com/"):
            raise ValueError(f"Binary or LFS file: {path}")
        suffix = PurePosixPath(path).suffix.lower()
        if suffix == ".json":
            if len(names) != 1:
                raise ValueError("Choose one JSON file or multiple JSONL files.")
            return prepare(content, False)
        if suffix == ".jsonl":
            raw.extend(content + b"\n")
        elif text.strip():
            raw.extend((json.dumps({"text": text}, ensure_ascii=False) + "\n").encode())
        if len(raw) > MAX_BYTES:
            raise ValueError("Over 32 MiB. Choose fewer files.")
    return prepare(bytes(raw), True)
