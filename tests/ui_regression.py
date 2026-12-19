"""Первый запуск и защита правок в Edge, без настоящих моделей и внешних API."""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def exercise(page, url, datasets):
    errors, prompts = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))

    def dismiss(dialog):
        prompts.append(dialog.type)
        dialog.dismiss()

    def button(name):
        return page.get_by_role("button", name=name, exact=True).first

    page.on("dialog", dismiss)
    page.set_default_timeout(7000)
    page.route("**/api/state?*", lambda r: r.fulfill(status=503), times=1)
    page.goto(url)
    expect(page.get_by_role("alert")).to_contain_text("503")
    button("Повторить").click()
    expect(page.locator(".picker .untrained")).to_be_visible()
    page.locator(".composer input[type=file]").set_input_files(
        {"name": "local.txt", "mimeType": "text/plain", "buffer": b"sample"}
    )
    attachment = page.locator(".contextRow .tag", has_text="local.txt")
    expect(attachment).to_be_visible()
    button("Найти в файле").click()
    expect(attachment).to_be_visible()
    expect(page.locator(".composer textarea")).to_have_value("/find ")
    attachment.click()
    page.locator(".composer textarea").fill("")
    button("Модели и API").click()
    expect(button("Загрузить")).to_be_disabled()
    page.locator("dialog select").first.select_option("local")
    expect(page.locator(".modelHint")).to_contain_text("Qwen2.5")
    expect(button("Загрузить")).to_be_disabled()
    page.keyboard.press("Escape")
    button("Обучить DUSHESS-AI").click()
    page.locator(".studioWindow .xterm").wait_for()
    choose = page.locator(".studioForm select").first
    run = button("Начать обучение")
    expect(run).to_be_enabled()
    choose.select_option("import.jsonl")
    button("Примеры").click()
    sample = page.locator(".inspection summary").first
    answer = page.locator(".inspection textarea").nth(1)
    sample.click()
    answer.fill("Правка")
    expect(run).to_be_disabled()
    button("Следующие примеры").click()
    button("Генератор").click()
    choose.select_option("curated-1.jsonl")
    page.keyboard.press("Escape")
    assert prompts == ["confirm"] * 4, prompts
    expect(choose).to_have_value("import.jsonl")
    expect(answer).to_have_value("Правка")
    button("Примеры").click()
    expect(answer).not_to_be_visible()
    button("К правкам").click()
    expect(answer).to_have_value("Правка")
    answer.fill("Ответ 0")
    expect(run).to_be_enabled()
    choose.select_option("curated-1.jsonl")
    sample.click()
    answer.fill("Исправление на первой странице")
    button("Следующие примеры").click()
    expect(sample).to_contain_text("Вопрос 10")
    sample.click()
    page.locator(".inspection input").first.uncheck()
    expect(run).to_be_disabled()
    assert page.locator(".studioWindow").evaluate(
        "d => d.scrollWidth <= d.clientWidth + 1"
    )
    page.locator(".saveCopy").click()
    expect(choose).not_to_have_value("curated-1.jsonl")
    expect(run).to_be_enabled()
    saved = datasets / choose.input_value()
    rows = [json.loads(line) for line in saved.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 11 and rows[0]["answer"] == "Исправление на первой странице"
    assert rows[-1]["question"] == "Вопрос 11"
    assert "Исправление" not in (datasets / "curated-1.jsonl").read_text(encoding="utf-8")
    page.set_viewport_size({"width": 1366, "height": 768})
    page.route(
        "**/api/github",
        lambda r: r.fulfill(json={"files": ["example.txt"], "sha": "a" * 40}),
    )
    button("GitHub").click()
    page.get_by_label("Репозиторий").fill("demo/example")
    button("Список файлов").click()
    paths = page.get_by_label("Файлы для обучения")
    paths.select_option("example.txt")
    expect(run).to_be_enabled()
    page.get_by_label("Ветка или коммит").fill("main")
    expect(paths).to_have_count(0)
    expect(run).to_be_disabled()
    page.keyboard.press("Escape")
    expect(page.locator("dialog[open]")).to_have_count(0)
    assert prompts == ["confirm"] * 4, prompts
    assert not errors, errors


def main():
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as work:
        datasets = Path(work) / "datasets"
        datasets.mkdir()
        for name in ("curated-1.jsonl", "import.jsonl"):
            (datasets / name).write_text(
                "".join(
                    json.dumps({"question": f"Вопрос {i}", "answer": f"Ответ {i}"}) + "\n"
                    for i in range(12)
                ),
                encoding="utf-8",
            )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        proc = subprocess.Popen(
            [sys.executable, "-B", "Chat.py", "--no-browser", "--port", str(port)],
            cwd=root,
            env={**os.environ, "DUSHESS_DATA": work},
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        try:
            for _ in range(120):
                try:
                    with urllib.request.urlopen(url + "/api/state", timeout=1):
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise AssertionError("Сервер не запустился")
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page(
                    viewport={"width": 390, "height": 844}, reduced_motion="reduce"
                )
                exercise(page, url, datasets)
                browser.close()
        finally:
            if proc.poll() is None:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
                proc.wait(25)
            assert proc.returncode == 0
    print("Первый запуск, правки, копия датасета и выбор источника проверены.")


if __name__ == "__main__":
    main()
