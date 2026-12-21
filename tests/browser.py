"""Проверка настоящего сервера и Edge в изолированном каталоге."""

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]


def main():
    with tempfile.TemporaryDirectory() as d:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        shutil.copytree(ROOT / "tests/fixtures", Path(d) / "datasets")
        model = ROOT / "data/models/Qwen2.5-0.5B-Instruct"
        local = Path(d) / "models" / model.name
        mini = ROOT / "data/models/dushess.pth"
        if mini.is_file():
            (Path(d) / "models").mkdir(exist_ok=True)
            shutil.copyfile(mini, Path(d) / "models" / mini.name)
        if model.is_dir():
            local.mkdir(parents=True)
            for f in model.iterdir():
                if f.is_file():
                    (local / f.name).hardlink_to(f)
        url = f"http://127.0.0.1:{port}"
        proc = subprocess.Popen(
            [sys.executable, "-B", "Chat.py", "--no-browser", "--port", str(port)],
            cwd=ROOT,
            env={**os.environ, "DUSHESS_DATA": d},
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
        try:
            for _ in range(120):
                try:
                    with urllib.request.urlopen(url + "/api/state", timeout=0.5) as r:
                        if r.status == 200:
                            break
                except OSError:
                    time.sleep(0.2)
            else:
                raise AssertionError("startup")
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True)
                page = browser.new_page(
                    viewport={"width": 1440, "height": 900}, reduced_motion="reduce"
                )
                page.set_default_timeout(5000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                probes = []

                def inspect(response):
                    if response.url == url + "/api/models":
                        provider = response.request.post_data_json["id"]
                        if provider in ("ollama", "lmstudio", "llama", "localai"):
                            probes.append(provider)
                            if response.status == 400:
                                print(
                                    "Поиск локальных моделей",
                                    provider,
                                    response.status,
                                    response.json().get("error", "")[:100],
                                )
                                return
                    if response.status >= 400:
                        errors.append((response.url, response.status))

                page.on("response", inspect)
                page.on(
                    "console",
                    lambda msg: (
                        print(msg.type, msg.text[:220])
                        if msg.type in ("error", "warning")
                        else None
                    ),
                )
                page.goto(url)
                page.wait_for_timeout(1200)

                def snap(name):
                    page.screenshot(
                        path=str(
                            Path(tempfile.gettempdir()) / ("dushess-" + name + ".png")
                        )
                    )

                def glass(selector):
                    state = page.locator(selector).evaluate("""
                        element => {
                          const glass = getComputedStyle(element,
                            element.matches('.shell') ? '::before' : null)
                          for(let parent=element.parentElement;parent;parent=parent.parentElement) {
                            if(getComputedStyle(parent).backdropFilter !== 'none') return parent.tagName
                          }
                          return [glass.backgroundColor, glass.backdropFilter, glass.borderTopWidth, glass.boxShadow]
                        }""")
                    assert isinstance(state, list), (selector, state)
                    assert state[0] == "rgba(18, 19, 27, 0.36)", state
                    expected = (
                        "none"
                        if selector == ".chatPane"
                        else "blur(5px) saturate(1.9) brightness(1.1)"
                    )
                    assert state[1] == expected and state[2] == "0px", state
                    assert state[3].count("inset") == 3, state
                    assert (
                        "0px 24px 38px" in state[3]
                        if selector == ".composer"
                        else "0px 20px 46px" in state[3]
                    ), state
                    if selector == ".chatPane":
                        assert page.locator(".sky").evaluate(
                            "s=>getComputedStyle(s).backgroundImage.includes('aurora')"
                        )

                snap("home")
                aside = page.locator("aside").bounding_box()
                assert aside and aside["width"] == 232
                dock = page.locator(".composer").bounding_box()
                pane = page.locator(".chatPane").bounding_box()
                assert dock and pane
                bottom = pane["y"] + pane["height"]
                assert abs(bottom - 889) < 1, pane
                assert (
                    dock["width"] == 720
                    and 30 <= bottom - dock["y"] - dock["height"] <= 36
                ), dock
                assert page.locator(".viewport").bounding_box() == pane
                assert page.locator(".composer").evaluate(
                    "d=>getComputedStyle(d).position === 'absolute'"
                )
                tools = page.locator(".composeTools").bounding_box()
                assert tools and tools["height"] == 28
                box = page.locator(".composer textarea")
                box.fill("@")
                menu = page.locator(".menu.mentions")
                menu.wait_for()
                selected = menu.locator('button[aria-selected="true"] strong')
                first = selected.inner_text()
                box.press("ArrowDown")
                assert first != selected.inner_text()
                box.press("ArrowUp")
                assert first == selected.inner_text()
                box.fill("@Cod")
                box.press("Enter")
                assert box.input_value() == "@Coder "
                assert not page.locator("article").count()
                box.press("@")
                menu.wait_for()
                snap("mentions")
                box.press("Escape")
                menu.wait_for(state="hidden")
                page.locator(".linked", has_text="Coder").click()
                assert "Coder" not in box.input_value()
                box.fill("")
                page.locator(".composer input[type=file]").set_input_files(
                    {"name": "данные.txt", "mimeType": "text/plain", "buffer": b"test"}
                )
                page.locator(".contextRow .tag", has_text="данные.txt").click()
                assert not page.locator(".contextRow .tag").count()
                for selector in ("aside", "header", ".composer", ".chatPane"):
                    glass(selector)
                page.locator(".picker").click()
                glass(".menu")
                snap("picker")
                page.locator(".menu button", has_text="DUSHESS-AI").click()
                assert page.locator(".picker").inner_text() == "DUSHESS-AI"
                if local.is_dir():
                    page.locator(".picker").click()
                    page.locator(".menu button", has_text="Qwen2.5").click()
                    assert "Qwen2.5" in page.locator(".picker").inner_text()
                page.get_by_title("Действия", exact=True).click()
                glass(".menu.right")
                page.keyboard.press("Escape")
                assert not errors, errors
                page.get_by_text("Посчитать", exact=True).click()
                box = page.locator(".composer textarea")
                box.press("Enter")
                page.get_by_text("360", exact=True).first.wait_for()
                if local.is_dir():
                    assert (
                        page.locator("article .by").first.inner_text().split()[0]
                        == "DUSHESS-AI"
                    )
                box.fill("теперь умножь на 2")
                box.press("Enter")
                page.get_by_text("720", exact=True).first.wait_for()
                page.get_by_title("Редактировать").last.click()
                box.fill("2 + 3")
                box.press("Enter")
                page.get_by_text("5", exact=True).first.wait_for()
                page.get_by_role("button", name="Назад", exact=True).click()
                page.get_by_text("720", exact=True).first.wait_for()
                assert len(probes) == len(set(probes)), probes
                page.get_by_text("EN", exact=True).click()
                page.get_by_text("Models", exact=True).first.click()
                page.locator("dialog .primary").wait_for()
                glass("dialog")
                snap("models")
                page.keyboard.press("Escape")
                page.get_by_text("Agents", exact=True).first.click()
                page.get_by_text("MCP", exact=True).first.click()
                page.get_by_text("Add server", exact=True).wait_for()
                page.get_by_text("Python", exact=True).first.click()
                tool = page.get_by_text("@example.word_count", exact=True).first
                tool.wait_for()
                if not tool.locator("input").is_checked():
                    tool.click()
                page.get_by_role("button", name="Save", exact=True).click()
                page.get_by_text("New chat", exact=True).click()
                page.locator(".picker").click()
                page.locator(".menu button", has_text="DUSHESS-AI").click()
                box.fill("@example")
                glass(".menu.mentions")
                box.press("Tab")
                assert box.input_value() == "@example.word_count "
                box.press_sequentially('{"text":"Раз два три"}')
                box.press("Enter")
                page.locator("article .actions").wait_for(timeout=35000)
                author = page.locator("article .reply .by")
                assert " ".join(author.inner_text().split()) == "DUSHESS-DEV DUSHESS-AI"
                assert author.locator("small").inner_text() == "DUSHESS-AI"
                assert author.evaluate(
                    """el => parseFloat(getComputedStyle(el.querySelector('small')).fontSize) < parseFloat(getComputedStyle(el).fontSize)"""
                )
                deck = page.locator("article .deck")
                assert deck.locator("button").count() == 1
                deck.locator(".traceToggle", has_text="example.word_count").click()
                assert deck.locator("button").count() == 1
                assert deck.locator(".traceToggle").get_attribute("title") == "Tool"
                assert "Python" in deck.locator(".traceToggle").inner_text()
                assert "Console" in deck.locator(".stageBody").inner_text()
                log = deck.locator(".stageBody")
                log.get_by_text("Анализ текста", exact=True).wait_for()
                assert log.locator("pre span").first.evaluate("s=>!!s.style.color")
                page.locator("article .actions").wait_for()
                assert log.locator("pre").inner_text().strip().endswith("3")
                snap("tool")
                if mini.is_file() or local.is_dir():
                    page.get_by_text("New chat", exact=True).click()
                    model_name = "DUSHESS-AI" if mini.is_file() else "Qwen2.5"
                    if not mini.is_file():
                        page.locator(".picker").click()
                        page.locator(".menu button", has_text=model_name).click()
                    box.fill("@programming @Coder Выведи сумму 2 + 3")
                    assert page.locator(".contextRow .linked").count() == 2
                    box.press("Enter")
                    page.locator("article .actions").wait_for(timeout=180000)
                    assert not page.locator(".reply .error").count()
                    assert deck.locator("button").count() == 1
                    deck.locator(".traceToggle", has_text="Activity").click()
                    assert deck.locator(".stageTitle").count() == 2
                    body = deck.locator(".stageBody")
                    assert "Role" in body.inner_text() and "Output" in body.inner_text()
                    assert (
                        model_name
                        in deck.locator(".stageTitle", has_text="Agent").inner_text()
                    )
                    snap("agents")
                    deck.locator(".stageTitle").last.press("ArrowUp")
                    assert deck.locator(".stageTitle").first.evaluate(
                        "s=>s===document.activeElement"
                    )
                    page.keyboard.press("Enter")
                    assert "Skill" in deck.locator(".stageTitle").first.inner_text()
                    assert "Instructions" in body.inner_text()
                    page.get_by_text("New chat", exact=True).click()
                    page.get_by_title("Knowledge base", exact=True).click()
                    page.locator("dialog .fileButton input").set_input_files(
                        {
                            "name": "notes.txt",
                            "mimeType": "text/plain",
                            "buffer": b"ZETA phrase",
                        }
                    )
                    page.get_by_text("notes.txt", exact=True).wait_for()
                    page.get_by_text("Retrieve document passages for replies").click()
                    page.get_by_role("button", name="Save", exact=True).click()
                    source = page.locator(".contextRow .tag", has_text="notes.txt")
                    source.click()
                    box.fill("/find ZETA")
                    box.press("Enter")
                    page.get_by_text(
                        "Attach a file and enter /find keyword.", exact=True
                    ).wait_for()
                    source.wait_for()
                    box.fill("/find ZETA")
                    box.press("Enter")
                    page.locator(".reply").last.get_by_text(
                        "ZETA phrase", exact=False
                    ).wait_for()
                    page.get_by_title("Knowledge base", exact=True).click()
                    page.get_by_text("Retrieve document passages for replies").click()
                    page.get_by_role("button", name="Save", exact=True).click()
                if local.is_dir():
                    page.locator(".picker").click()
                    page.locator(".menu button", has_text="Qwen2.5").click()
                page.get_by_role("button", name="Studio").first.click()
                page.get_by_text("Start training", exact=True).wait_for()
                page.wait_for_timeout(600)
                page.locator(".console .xterm").wait_for()
                snap("studio")
                page.get_by_text("Distillation", exact=True).click()
                sample = page.get_by_text("Generate samples", exact=True)
                sample.wait_for()
                assert sample.is_disabled()
                assert page.locator("dialog .grid select").count() >= 2
                snap("distill")
                page.locator(".labTabs").get_by_text("Training", exact=True).click()
                page.get_by_text("Web pages", exact=True).click()
                page.get_by_text("Preview pages", exact=True).wait_for()
                page.keyboard.press("Escape")
                page.get_by_text("RU", exact=True).click()
                page.get_by_text("Новый чат", exact=True).click()
                box.fill("**Привет**\n\n> Тест\n\n~~~python\nprint(42)\n~~~")
                page.locator(".preview pre").wait_for()
                box.fill("Как проверить безударную гласную?")
                box.press("Enter")
                page.locator(".reply .rich").last.wait_for()
                page.wait_for_timeout(500)
                page.get_by_text("russian.jsonl · 1", exact=True).wait_for()
                snap("chat")
                if local.is_dir():
                    box.fill("Напиши одно слово на русском языке.")
                    box.press("Enter")
                    page.locator("article").nth(1).locator(
                        ".reply .rich p"
                    ).first.wait_for(timeout=65000)
                    page.locator("article").nth(1).locator(".actions").wait_for(
                        timeout=60000
                    )
                    assert not page.locator(".reply .error").count()
                box.fill("**x**\n\n|A|B|\n|---|---|\n|1|2|\n\n$x^2$")
                page.locator(".preview table").wait_for()
                page.locator(".preview .katex").wait_for()
                box.fill("$x^2$")
                page.locator(".preview table").wait_for(state="detached")
                page.locator(".preview .katex").wait_for()
                box.fill("\x1b[38;2;12;34;56;1;3;4mXYZ\x1b[0m")
                page.locator(".preview span", has_text="XYZ").first.wait_for()
                style = page.locator(".preview pre span").first.evaluate(
                    "s=>[s.style.color,s.style.fontStyle,s.style.textDecoration]"
                )
                assert (
                    style[0] == "rgb(12, 34, 56)"
                    and style[1] == "italic"
                    and style[2] == "underline"
                ), style
                box.fill(r"\x1b[31mДва" + "\n" + r"слова\x1b[0m\x1b[32mТри\x1b[0m")
                page.locator(".preview span", has_text="Три").wait_for()
                spans = page.locator(".preview pre span")
                assert spans.first.inner_text() == "Два\nслова"
                assert spans.nth(1).inner_text() == "Три"
                assert spans.first.evaluate("s=>s.style.color") != spans.nth(
                    1
                ).evaluate("s=>s.style.color")
                box.fill(
                    r"\033[38;5;202;1;2mПалитра\033[0m\033[31;44;7mИнверсия\033[0m"
                )
                page.locator(".preview span", has_text="Инверсия").wait_for()
                assert spans.first.evaluate(
                    "s=>[s.style.color,s.style.fontWeight,s.style.opacity]"
                ) == ["rgb(255, 95, 0)", "700", "0.55"]
                assert spans.nth(1).evaluate(
                    "s=>[s.style.color,s.style.backgroundColor]"
                ) == ["rgb(0, 0, 187)", "rgb(187, 0, 0)"]
                mobile = browser.new_page(
                    viewport={"width": 390, "height": 844},
                    is_mobile=True,
                    has_touch=True,
                )
                mobile.goto(url)
                mobile.wait_for_timeout(1200)
                snap_mobile = Path(tempfile.gettempdir()) / "dushess-mobile.png"
                mobile.screenshot(path=str(snap_mobile))
                assert mobile.evaluate("document.body.scrollWidth <= innerWidth")
                mobile.locator(".composer textarea").fill("**Привет**\n" * 7)
                mobile.locator(".preview").wait_for()
                mobile.wait_for_function("""() => {
                  const pane=document.querySelector('.chatPane')
                  const dock=document.querySelector('.composer').getBoundingClientRect()
                  return Math.abs(dock.height-parseFloat(getComputedStyle(pane).getPropertyValue('--dock-height')))<1 &&
                    dock.bottom <= pane.getBoundingClientRect().bottom-14 &&
                    dock.left>0 && dock.right<innerWidth
                }""")
                mobile.locator(".composer textarea").fill("2 + 3")
                mobile.locator(".send").click()
                mobile.get_by_text("5", exact=True).first.wait_for()
                assert mobile.locator(".actions").evaluate(
                    "a=>a.getBoundingClientRect().bottom < document.querySelector('.composer').getBoundingClientRect().top"
                )
                browser.close()
                assert not errors, errors
                print("BROWSER OK")
        finally:
            if proc.poll() is None:
                import signal

                try:
                    proc.send_signal(signal.CTRL_BREAK_EVENT)
                    proc.wait(12)
                except OSError, subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait()
            with socket.socket() as check:
                assert check.connect_ex(("127.0.0.1", port)) != 0
            print("PORT FREE", proc.returncode)
            assert proc.returncode == 0


if __name__ == "__main__":
    main()
