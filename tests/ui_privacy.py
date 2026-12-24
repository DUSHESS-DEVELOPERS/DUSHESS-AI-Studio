"""Проверка собранного интерфейса без сервера, хранилища ОС и внешних запросов."""

import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

STUB = """
const providers = [
  {id:"mini", kind:"mini", name:"Mini", model:"Mini", url:""},
  {id:"remote", kind:"ollama", name:"Hosted", url:"https://model.example/v1"},
  {id:"localai", kind:"localai", name:"Local", url:"http://127.0.0.1:8080/v1"}
].map(p => ({model:"",system:"",temp:1,top_p:1,top_k:10,limit:100,penalty:1,...p}))
const servers = [
  {id:"example",kind:"stdio",address:"demo",args:[],enabled:true,allowed:[]}
]
const state = {settings:{providers,servers,plugins:[],agents:[]},chats:[],keys:[],
  skills:{},plugins:{},datasets:[],facts:{},kb:[],rules:{}}
window.calls = []
window.fetch = async (url, opts) => {
  const data = opts.body ? JSON.parse(opts.body) : {}
  const route = url.split("?")[0]
  window.calls.push({route, data, mode:opts.mode, redirect:opts.redirect, cache:opts.cache})
  if (route === "/api/settings") state.settings = data
  if (route === "/api/state") return Response.json(state)
  if (route === "/api/health") return Response.json({ram:1,total:2,servers:{}})
  if (route === "/api/extensions") return Response.json({skills:{},plugins:{}})
  if (route === "/api/models") return Response.json(["example"])
  if (route === "/api/mcp") return Response.json({tools:[{name:"test_tool"}]})
  if (route.endsWith("/logs")) return Response.json("")
  return Response.json(true)
}
"""


def exercise(page):
    def button(name):
        return page.get_by_role("button", name=name, exact=True).first

    def requests(route):
        return page.evaluate("r => calls.filter(x=>x.route===r).map(x=>x.data)", route)

    page.locator(".picker").click()
    page.get_by_role("button", name="Local · example").wait_for()
    page.keyboard.press("Escape")
    button("Модели и API").click()
    provider = page.locator("dialog select").first
    provider.select_option("remote")
    page.get_by_text("API-ключ и заголовки").click()
    key, headers = page.locator("dialog input[type=password]").all()
    key.fill("sample")
    headers.fill("private_marker")
    button("Сохранить секреты").click()
    notice = page.locator("dialog .notice")
    notice.wait_for()
    assert "private_marker" not in notice.inner_text()
    headers.fill('{"X-Test":42}')
    button("Сохранить секреты").click()
    assert not requests("/api/secret") and not requests("/api/settings")
    assert [d["id"] for d in requests("/api/models")] == ["localai", "mini"]

    address = "https://new.example/v1"
    page.get_by_label("Base URL").fill(address)
    expect(key).to_have_value("")
    expect(headers).to_have_value("")
    button("Обнаружить").click()
    target = {"address": address, "kind": "ollama"}
    page.get_by_text("Доступно моделей", exact=False).wait_for()
    assert requests("/api/models")[-1] == {
        "id": "remote",
        "expected": target,
        "load": False,
    }
    page.get_by_text("API-ключ и заголовки").click()
    key.fill("sample")
    headers.fill('{"X-Test":"test"}')
    button("Сохранить секреты").click()
    expect(key).to_have_value("")
    expect(headers).to_have_value("")
    assert requests("/api/secret") == [
        {
            "id": "remote",
            "server": False,
            "key": "sample",
            "headers": {"X-Test": "test"},
            "expected": target,
        }
    ]
    page.once("dialog", lambda dialog: dialog.dismiss())
    button("Очистить").click()
    assert len(requests("/api/secret")) == 1
    page.keyboard.press("Escape")
    button("Агенты").click()
    button("MCP").click()
    button("Подключить и проверить").click()
    tool = page.get_by_text("test_tool", exact=True)
    tool.wait_for()
    page.get_by_text("Переменные окружения или заголовки").click()
    env = page.locator("dialog input[type=password]")
    env.fill('{"TEST":"sample"}')
    page.get_by_placeholder("По одному аргументу на строку").fill("different")
    expect(env).to_have_value("")
    expect(tool).to_have_count(0)
    assert requests("/api/mcp") == [
        {"id": "example", "expected": {"address": "demo", "kind": "stdio", "args": []}}
    ]
    page.keyboard.press("Escape")

    page.locator(".composer textarea").fill(
        "[Документ](https://docs.example/guide) [Путь](/api/state) "
        "[С логином](https://demo@docs.example/) ![Пример](https://img.example/)"
    )
    preview = page.locator(".preview")
    expect(preview).to_contain_text("Документ Путь С логином Пример")
    link = preview.get_by_role("link")
    expect(link).to_have_count(1)
    expect(link).to_have_attribute("href", "https://docs.example/guide")
    assert {"noreferrer", "noopener"} <= set(link.get_attribute("rel").split())
    expect(preview.locator("img")).to_have_count(0)
    page.locator("aside input[type=file]").set_input_files(
        {
            "name": "chat.json",
            "mimeType": "application/json",
            "buffer": b"[private_marker]",
        }
    )
    expect(page.locator(".notice")).to_contain_text("Проверьте формат JSON")
    assert not requests("/api/import")
    assert page.evaluate("""calls.every(x => x.mode === 'same-origin' &&
        x.redirect === 'error' && x.cache === 'no-store')""")


def main():
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else "frontend/dist").resolve()
    origin = "http://127.0.0.1:8501"
    unexpected = []

    def serve(route):
        url = route.request.url
        path = (directory / (urlsplit(url).path.lstrip("/") or "index.html")).resolve()
        if (
            url.startswith(origin + "/")
            and path.is_relative_to(directory)
            and path.is_file()
        ):
            route.fulfill(path=path)
        else:
            unexpected.append(route.request.resource_type)
            route.abort()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(reduced_motion="reduce")
        page.set_default_timeout(5000)
        page.on("pageerror", lambda _: unexpected.append("pageerror"))
        page.route("**/*", serve)
        page.add_init_script(STUB)
        page.goto(origin)
        exercise(page)
        assert not unexpected, unexpected
        browser.close()
    print("Проверены адресаты, секреты, локальное обнаружение моделей и ссылки.")


if __name__ == "__main__":
    main()
