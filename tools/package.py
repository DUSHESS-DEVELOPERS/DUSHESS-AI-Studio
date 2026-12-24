"""Сборка переносимой версии Windows со статическим интерфейсом и Python WASI."""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import tomllib
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend"
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
VERSION = PROJECT["version"]
REQUIREMENTS = "\n".join(PROJECT["dependencies"]) + "\n"
WINDOWS_FILES = (
    "Start.cmd", "Qwen.cmd", "Qwen.py", "README.txt", "requirements.txt", "windows.lock"
)
SOURCES = (
    "Chat.py",
    "AUTHORS.md",
    "CHANGELOG.md",
    "pyproject.toml",
    "Agent.md",
    "extensions/python_tools/example.py",
    "mcp/servers.example.json",
    "skills/analysis.md",
    "skills/programming.md",
    "skills/reviewer.yaml",
    "skills/writing.md",
)


# Новые модули добавляйте явно после проверки их содержимого.
BACKEND_FILES = (
    "backend/__init__.py",
    "backend/agents/__init__.py",
    "backend/agents/functions.py",
    "backend/agents/mcp_client.py",
    "backend/agents/runtime.py",
    "backend/config.py",
    "backend/core/__init__.py",
    "backend/core/chat.py",
    "backend/core/facts.py",
    "backend/files.py",
    "backend/main.py",
    "backend/providers/__init__.py",
    "backend/providers/local.py",
    "backend/providers/mini.py",
    "backend/providers/registry.py",
    "backend/store.py",
    "backend/tools/__init__.py",
    "backend/tools/documents.py",
    "backend/tools/guides.py",
    "backend/tools/native.py",
    "backend/tools/wasm.py",
    "backend/training/__init__.py",
    "backend/training/builder.py",
    "backend/training/dataset.py",
    "backend/training/engine.py",
    "backend/training/lessons.py",
    "backend/training/library.py",
    "backend/training/lora.py",
    "backend/training/sources.py",
    "backend/training/studio.py",
    "backend/training/teacher.py",
    "backend/training/web.py",
)


def backend_sources(root: Path):
    for path in (root / "backend").rglob("*.py"):
        name = path.relative_to(root).as_posix()
        if name not in BACKEND_FILES:
            raise ValueError(f"Неожиданный модуль в backend — {name}")
    return {name: source(root / name) for name in BACKEND_FILES}


def dist_allowed(relative: Path) -> bool:
    return relative.as_posix() in ("index.html", "mark.svg") or (
        relative.parent == Path("assets")
        and re.fullmatch(
            r"[A-Za-z0-9_-]+-[A-Za-z0-9_-]{8}\.(css|js|svg|ttf|woff2?)",
            relative.name,
        )
        is not None
    )


def notice_allowed(name: str) -> bool:
    if not name.lower().startswith(("license", "licence", "notice", "copying", "ofl")):
        return False
    if not re.fullmatch(
        r"(license|licence|notice|copying|ofl)([-.](mit|apache(-2\.0)?|bsd|isc))?(\.(md|txt))?",
        name.lower(),
    ):
        raise ValueError(f"Проверьте имя файла лицензии перед сборкой — {name}")
    return True


def windows_text(data):
    return data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


def check_lock(raw, requirements):
    """Only pinned wheels, one SHA-256 per package, no pip options or URLs."""
    pins = {}
    for row in raw.decode("ascii").splitlines():
        match = re.fullmatch(
            r"([a-z0-9]+(?:-[a-z0-9]+)*)==([a-zA-Z0-9.+]+) --hash=sha256:[0-9a-f]{64}",
            row,
        )
        if not match or match[1] in pins:
            raise ValueError("Проверьте формат и повторы в windows.lock")
        pins[match[1]] = match[2]
    for row in requirements.splitlines():
        name, version = row.split("==")
        if pins.get(name) != version:
            raise ValueError(f"Проверьте версию {name} в windows.lock")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source(path):
    if path.is_symlink() or path.resolve() != path or not path.is_file():
        raise ValueError(f"Недоступен исходный файл {path}")
    return path.read_bytes()


def licenses():
    lock = json.loads((FRONTEND / "package-lock.json").read_text("utf-8"))
    if lock["version"] != VERSION:
        raise ValueError("Разные версии в package-lock.json и pyproject.toml")
    for key, spec in sorted(lock["packages"].items()):
        if not key or spec.get("dev"):
            continue
        path = FRONTEND / key
        if not path.resolve().is_relative_to(FRONTEND / "node_modules"):
            raise ValueError(key)
        pkg = json.loads(source(path / "package.json"))
        if pkg["version"] != spec["version"]:
            raise ValueError(f"Другая версия {key}. Выполните npm ci.")
        name = key.removeprefix("node_modules/").replace(
            "/node_modules/", "/dependencies/"
        )
        base = f"licenses/{name}/"
        notices = [f for f in path.iterdir() if f.is_file() and notice_allowed(f.name)]
        if notices:
            for f in notices:
                yield base + f.name, source(f)
            continue

        # У этих пакетов сведения об авторах и лицензии есть только в README и package.json.
        if pkg.get("license") != "MIT" or pkg["name"] not in (
            "@uiw/codemirror-extensions-basic-setup",
            "@uiw/react-codemirror",
            "rehype-katex",
            "remark-math",
        ):
            raise ValueError(f"Нет текста лицензии {key}")
        readme = next(f for f in path.iterdir() if f.name.lower() == "readme.md")
        notice = (
            source(readme).decode().split("## License\n", 1)[1].strip().split("\n\n")[0]
        )
        terms = source(FRONTEND / "node_modules/react/LICENSE").decode()
        grant = terms[terms.index("Permission is hereby granted") :]
        author = pkg["author"].split("<")[0].strip()
        text = f"{pkg['name']} {pkg['version']}\n{author}\n{notice}\n\nMIT License\n\n{grant}"
        yield base + "LICENSE", text.encode()


def contents():
    if (ROOT / "requirements.txt").read_text("utf-8") != REQUIREMENTS:
        raise ValueError(
            "Обновите зависимости командой python tools/package.py --requirements-only"
        )
    if VERSION not in (ROOT / "README.txt").read_text("utf-8-sig").splitlines()[0]:
        raise ValueError("Обновите версию в README.txt")
    files = {name: source(ROOT / name) for name in SOURCES}
    for name in WINDOWS_FILES:
        files[name] = windows_text(source(ROOT / name))
    check_lock(files["windows.lock"], REQUIREMENTS)
    files.update(backend_sources(ROOT))
    runtime = "data/runtime/python.zip"
    expected = re.search(
        rb'^SHA = "([0-9a-f]{64})"$',
        files["backend/tools/wasm.py"].replace(b"\r\n", b"\n"),
        re.M,
    )
    files[runtime] = source(ROOT / runtime)
    if (
        not expected
        or hashlib.sha256(files[runtime]).hexdigest() != expected[1].decode()
    ):
        raise ValueError("Проверка SHA-256 Python WASI не пройдена")

    dist = FRONTEND / "dist"
    index = source(dist / "index.html").decode()
    if VERSION not in index or not re.search(r'<script\b[^>]+src="/assets/', index):
        raise ValueError("Проверьте сборку и версию интерфейса")
    for path in dist.rglob("*"):
        if path.is_dir():
            continue
        relative = path.relative_to(dist)
        if not dist_allowed(relative):
            raise ValueError(f"Неожиданный файл в dist — {relative}")
        files[path.relative_to(ROOT).as_posix()] = source(path)
    for href in re.findall(r'(?:src|href)="(/[^"]+)"', index):
        if "frontend/dist" + href not in files:
            raise ValueError(f"Отсутствует ресурс {href}")
    files.update(licenses())
    return files


def package(out):
    files = contents()
    out.mkdir(parents=True, exist_ok=True)
    name = f"DUSHESS-AI-Studio-{VERSION}.zip"
    with tempfile.TemporaryDirectory(dir=out) as folder:
        path = Path(folder) / name
        with zipfile.ZipFile(path, "x") as archive:
            for key, data in sorted(files.items()):
                info = zipfile.ZipInfo(key)
                info.create_system = 3
                info.external_attr = 0o100644 << 16
                archive.writestr(
                    info, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9
                )
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() or set(archive.namelist()) != files.keys():
                raise ValueError("Проверка ZIP не пройдена")
        sha = digest(path)
        checksum = path.with_suffix(".zip.sha256")
        checksum.write_text(f"{sha}  {name}\n", encoding="ascii", newline="\n")
        path.replace(out / name)
        checksum.replace(out / checksum.name)
    print(f"{out / name} · {len(files)} файлов\nSHA-256 {sha}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=ROOT.parent / "builds/release")
    parser.add_argument(
        "--skip-build",
        action="store_true",
        help="Использовать проверенный frontend/dist",
    )
    parser.add_argument(
        "--requirements-only",
        action="store_true",
        help="Обновить только requirements.txt",
    )
    args = parser.parse_args()
    if args.requirements_only:
        (ROOT / "requirements.txt").write_text(
            REQUIREMENTS, encoding="utf-8", newline="\r\n"
        )
        return
    if not args.skip_build:
        npm = shutil.which("npm")
        if not npm:
            parser.error(
                "Нужен npm в PATH. Перед первой сборкой выполните npm ci в frontend."
            )
        subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)
    package(args.out.resolve())


if __name__ == "__main__":
    main()
