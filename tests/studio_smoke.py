"""Браузер и тестовый API работают на loopback. Установка и ключи пользователя не нужны."""

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright


class Endpoint(BaseHTTPRequestHandler):
    replies = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.replies.append(data)
        system = data["messages"][0]["content"]
        if "Generate a distinct" in system:
            text = json.dumps(dict(question="Столица Италии?", answer="Рим."))
        elif "critique" in system:
            text = json.dumps(dict(score=90, answer="Рим.", critique="Проверено."))
        else:
            text = "Рим."
        line = json.dumps(
            dict(choices=[dict(delta=dict(content=text), finish_reason="stop")])
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"data: {line}\n\ndata: [DONE]\n\n".encode())


def main():
    root = Path(__file__).resolve().parents[1]
    with (
        tempfile.TemporaryDirectory() as work,
        ThreadingHTTPServer(("127.0.0.1", 0), Endpoint) as endpoint,
    ):
        Thread(target=endpoint.serve_forever, daemon=True).start()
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
                    with urllib.request.urlopen(url + "/api/state", timeout=1) as r:
                        settings = json.load(r)["settings"]
                    break
                except OSError:
                    time.sleep(0.2)
            else:
                raise AssertionError("Сервер не запустился")
            for p in settings["providers"]:
                if p["id"] in ("custom", "lite"):
                    p.update(
                        url=f"http://127.0.0.1:{endpoint.server_port}/v1",
                        model={"custom": "Mentor", "lite": "Student"}[p["id"]],
                    )
            with urllib.request.urlopen(
                urllib.request.Request(
                    url + "/api/settings",
                    json.dumps(settings).encode(),
                    headers={"Content-Type": "application/json", "X-Dushess": "1"},
                )
            ) as r:
                assert r.status == 200
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page(
                    viewport={"width": 1440, "height": 920}, reduced_motion="reduce"
                )
                page.set_default_timeout(8000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("dialog", lambda d: d.accept())
                page.goto(url)

                def btn(name):
                    return page.get_by_role("button", name=name, exact=True).first

                def snap(name):
                    page.screenshot(
                        path=str(
                            Path(tempfile.gettempdir())
                            / ("dushess-lab-" + name + ".png")
                        )
                    )

                btn("Студия").click()
                page.locator(".studioWindow .xterm").wait_for()
                snap("main")
                btn("Генератор").click()
                form = page.locator(".studioForm")
                form.locator("select").first.select_option("custom")
                form.locator(".lessonPrompt").fill("Названия столиц")
                form.locator('input[type="number"]').first.fill("1")
                snap("self")
                btn("Создать датасет").click()
                page.locator(".statusLine", has_text="Готово").wait_for()
                assert len(Endpoint.replies) == 2
                btn("Открыть датасет").click()
                page.locator(".inspection summary").first.click()
                page.locator(".inspection textarea").last.fill("Рим — столица Италии.")
                snap("samples")
                page.locator(".inspection button", has_text="Сохранить копию").click()
                page.locator(
                    ".studioForm option:checked", has_text="curated-"
                ).wait_for(state="attached")
                assert (
                    "Рим — столица"
                    in next((Path(work) / "datasets").glob("curated-*")).read_text()
                )
                btn("Обучение по API").click()
                form.locator("select").first.select_option("custom")
                form.locator("select").first.select_option("lite")
                form.locator(".teacherOverride summary").click()
                form.locator(".teacherOverride input").fill("Mentor")
                form.locator(".teacherOverride summary").click()
                form.locator("select").nth(1).select_option("lite")
                form.locator(".lessonPrompt").fill("Научи отвечать о столицах.")
                form.locator('input[type="number"]').first.fill("1")
                snap("api")
                btn("Начать урок").click()
                page.locator(".monitor", has_text="coach-").wait_for()
                page.locator(".statusLine", has_text="Готово").wait_for()
                assert len(Endpoint.replies) == 5, Endpoint.replies
                assert [v["model"] for v in Endpoint.replies[2:]] == [
                    "Mentor",
                    "Student",
                    "Mentor",
                ]
                assert (
                    "Научи отвечать" in Endpoint.replies[2]["messages"][-1]["content"]
                )
                page.locator('textarea[aria-label="Инструкция для чата"]').fill(
                    "Кратко"
                )
                btn("Применить к чату").click()
                page.locator(".studioForm .good", has_text="Активен").wait_for()
                btn("Чат с учеником").click()
                page.locator(".labTools .activeProfile").wait_for()
                assert "Student" in page.locator(".picker").inner_text()
                page.locator(".labTools button").first.click()
                btn("ИИ-чат").click()
                page.locator(".labTools").wait_for()
                page.locator(".labTools .toolGroup", has_text="MCP").click()
                page.locator("dialog[open] .tabs .chosen", has_text="MCP").wait_for()
                page.keyboard.press("Escape")
                page.locator(".labTools").wait_for()
                page.locator(".picker svg[aria-label='Профиль активен']").wait_for()
                box = page.locator(".composer textarea")
                page.locator(".toolOption button", has_text="@Coder").click()
                assert "@Coder" in box.input_value()
                snap("chat")
                box.fill("Столица Италии?")
                box.press("Enter")
                page.locator("article .actions").wait_for()
                assert "Рим" in page.locator("article .reply").inner_text()
                sent = Endpoint.replies[-1]["messages"]
                assert (
                    "Кратко" in sent[0]["content"] and sent[-2]["content"] == "Рим."
                ), sent
                page.locator(".labTools button", has_text="Создать датасет").click()
                page.locator(
                    ".inspection summary", has_text="Столица Италии"
                ).wait_for()
                btn("Обучение по API").click()
                btn("Отключить").click()
                page.locator(".studioForm .good", has_text="Активен").wait_for(
                    state="hidden"
                )
                form.locator("select").nth(1).select_option("mini")
                assert (
                    form.locator(".lessonPrompt").input_value()
                    == "Научи отвечать о столицах."
                )
                page.set_viewport_size({"width": 390, "height": 844})
                snap("mobile")
                assert page.locator(".studioWindow").evaluate(
                    "d=>d.scrollWidth<=d.clientWidth+1"
                )
                page.set_viewport_size({"width": 1440, "height": 920})
                btn("Начать урок").click()
                page.locator(".monitor a", has_text="Скачать веса").or_(
                    page.locator(".monitor .error")
                ).first.wait_for(timeout=100000)
                assert (Path(work) / "models/dushess.pth").is_file(), page.locator(
                    ".monitor"
                ).inner_text()
                snap("trained")
                assert not errors, errors
                assert len(Endpoint.replies) == 8, len(Endpoint.replies)
                print("Студия, API, профиль, чат и обучение DUSHESS-AI проверены.")
                browser.close()
        finally:
            endpoint.shutdown()
            if proc.poll() is None:
                proc.send_signal(signal.CTRL_BREAK_EVENT)
                proc.wait(25)
            assert proc.returncode == 0


if __name__ == "__main__":
    main()
