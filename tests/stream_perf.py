"""Нагрузка веб-клиента на синтетических данных. Запуск из корня через -m tests.stream_perf."""

import json
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from statistics import median
from threading import Thread

from playwright.sync_api import sync_playwright


class Static(SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        return


# Время подачи не зависит от того, успел ли отрисоваться предыдущий пакет.
STUB = r"""
const count=120
const state={settings:{providers:[{id:"local",model:"Test",name:"Test",kind:"local"}],plugins:[],servers:[],agents:[],memory:true},chats:[{id:1,title:"Тестовый диалог",leaf:count}],skills:{},plugins:{},local:true}
const rows=Array.from({length:count},(_,i)=>({id:i+1,parent:i||null,chat:1,question:"Вопрос "+i,answer:"История **диалога** № "+i+".\n\nПроверка прокрутки и рендеринга.",model:"local",status:"done",vote:0,files:[],events:[]}))
const chunks=Array.from({length:480},(_,i)=>["**Блок ",""+i,"**. ","Формула ","$x^2$. ","Текст ","ответа.","\n\n","~~~js\n","let x=","3;\n","~~~\n\n"][i%12])
window.fetch=async (url,opts)=>{
 if(url==="/api/chat"){
   return new Response(new ReadableStream({start(c){
     const encoder=new TextEncoder()
     const send=e=>c.enqueue(encoder.encode("data: "+JSON.stringify(e)+"\n\n"))
     send({type:"begin",id:count+1,chat:1})
     let n=0
     const start=performance.now()
     const timer=setInterval(()=>{
       while(n<chunks.length && n*8<performance.now()-start)send({type:"delta",text:chunks[n++]})
       if(n===chunks.length){
         clearInterval(timer)
         send({type:"finish",status:"done"})
         c.close()
       }
     },8)
   }}))
 }
 return Response.json(url.startsWith("/api/state")?state:url.includes("/tree/")?rows:url.includes("health")?{ram:1,total:2}:{skills:{},plugins:{}})
}
"""
RUN = r"""async scrollUp=>{
 const viewport=document.querySelector(".viewport")
 const first=document.querySelector("article .rich p")
 const frames=[]
 let mutations=0, stop=false, previous
 const watcher=new MutationObserver(()=>mutations++)
 watcher.observe(document.querySelector(".transcript"),{childList:true,subtree:true,characterData:true})
 function frame(now){
   if(previous)frames.push(now-previous)
   previous=now
   if(!stop)requestAnimationFrame(frame)
 }
 const wait=ms=>new Promise(r=>setTimeout(r,ms))
 const begin=performance.now()
 requestAnimationFrame(frame)
 document.querySelector(".send").click()
 await wait(1450)
 const code=document.querySelector("article:last-child .reply .code")
 let top
 if(scrollUp){
   viewport.dispatchEvent(new WheelEvent("wheel",{deltaY:-800,bubbles:true}))
   viewport.scrollTop-=800
   await wait(140)
   top=viewport.scrollTop
 }
 await wait(2500)
 while(document.querySelector(".typing") && performance.now()-begin<12000)await wait(30)
 await wait(260)
 stop=true
 watcher.disconnect()
 const gap=viewport.scrollHeight-viewport.scrollTop-viewport.clientHeight
 const blocks=document.querySelectorAll("article:last-child .reply .code").length
 if(blocks!==40)throw Error("Блоков кода: "+blocks)
 if(document.querySelectorAll("article:last-child .katex").length!==40)throw Error("Потеряны формулы")
 const retained=Number(!!code?.isConnected && first?.isConnected)
 const drift=scrollUp?Math.abs(viewport.scrollTop-top):gap
 frames.sort((a,b)=>a-b)
 return {drift,retained,fps:1000*frames.length/frames.reduce((a,b)=>a+b),p95:frames[Math.floor(frames.length*.95)],long:frames.filter(x=>x>25).length,mutations}
}"""


def check_stream(page):
    # Управляем выдачей явно, включая последний пакет перед отменой.
    page.evaluate(r"""() => {
      const fallback = window.fetch
      let id = 200
      window.fetch = (url, opts) => {
        if (url !== '/api/chat') return fallback(url, opts)
        return new Response(new ReadableStream({ start(c) {
          const encoder = new TextEncoder()
          const emit = e => c.enqueue(encoder.encode('data: '+JSON.stringify(e)+'\n\n'))
          window.push = emit
          window.finish = () => {emit({type:'finish',status:'done'}); c.close()}
          opts.signal.addEventListener('abort', () => c.error(opts.signal.reason))
          emit({type:'begin',id:id++,chat:1})
          emit({type:'delta',text:'Первый блок\n\nВторой'})
        }}))
      }
    }""")
    box = page.locator(".composer textarea")
    page.locator(".jumpEnd").click()
    page.wait_for_function("""() => {
      const el=document.querySelector('.viewport')
      return el.scrollHeight-el.clientHeight-el.scrollTop<1 && document.querySelector('.jumpEnd').hidden
    }""")
    for draft in ["**Пример**\n" * 10, ""]:
        box.fill(draft)
        page.wait_for_function("""() => {
          const actions=document.querySelector('article:last-child .actions').getBoundingClientRect()
          const dock=document.querySelector('.composer').getBoundingClientRect()
          const height=parseFloat(getComputedStyle(document.querySelector('.chatPane')).getPropertyValue('--dock-height'))
          return Math.abs(dock.height-height)<1 && dock.top-actions.bottom>16 && dock.top-actions.bottom<38
        }""")
    box.fill("Размышление и агенты")
    box.press("Enter")
    active = page.locator("article[data-live] .reply")
    active.locator("[data-tip]").wait_for()
    page.evaluate("""() => {
        push({type:"replace",text:"<think>Анализ вопроса"})
        push({type:"skill",name:"programming",model:"Test",text:"Навык"})
    }""")
    active.locator(".thinking summary").click()
    active.locator(".thoughtText [data-tip]").wait_for()
    page.evaluate("""() => {
        push({type:"start",name:"Coder",text:"Test",model:"Test",role:"Проверка кода"})
    }""")
    active.locator(".deck.executing .traceToggle", has_text="Coder").wait_for()
    page.evaluate("""() => {
        push({type:"agent",name:"Coder",text:"Готовый код",model:"Test",role:"Проверка кода"})
        push({type:"delta",text:"</think>Сводка"})
    }""")
    active.locator(".thought:not(.thinking)").wait_for()
    active.locator(".traceToggle", has_text="Ход работы").click()
    assert active.locator(".stageTitle").count() == 2
    assert "Агент" in active.locator(".stageTitle").last.inner_text()
    assert "Проверка кода" in active.locator(".stageBody").inner_text()
    assert "Готовый код" in active.locator(".stageBody").inner_text()
    assert active.locator("[data-tip]").count() == 1
    page.evaluate("finish()")
    page.locator("article[data-live]").wait_for(state="detached")
    assert not page.locator("[data-tip]").count()
    box.fill("Отмена")
    box.press("Enter")
    active = page.locator("article[data-live] .reply")
    active.get_by_text("Второй", exact=True).wait_for()
    page.evaluate("""async () => {
      push({type:"delta",text:" фрагмент"})
      await new Promise(resolve=>setTimeout(resolve, 5))
      document.querySelector(".send").click()
    }""")
    last = page.locator("article:last-child .reply")
    last.get_by_text("Генерация остановлена", exact=True).wait_for()
    assert "Второй фрагмент" in last.inner_text()
    box.fill("Замена, ссылки и консоль")
    box.press("Enter")
    active.get_by_text("Второй", exact=True).wait_for()
    page.evaluate(r"""() => {
      push({type:"log",name:"Тест",text:"\x1b[3"})
      push({type:"log",name:"Тест",text:"1mКрасный\x1b[0m"})
      push({type:"replace",text:"[Ссылка][a]\n\n~~~python\nx=1\n\ny=2\n~~~\n\n"})
    }""")
    active.locator(".code").wait_for()
    active.locator(".traceToggle").click()
    assert active.locator(".stageBody pre span").first.evaluate("s=>!!s.style.color")
    page.evaluate(r"""() => {push({type:"delta",text:"[a]: /пример"}); finish()}""")
    last.locator("a").wait_for()
    assert "Первый блок" not in last.inner_text()
    assert last.locator(".code pre").inner_text() == "x=1\n\ny=2"
    assert last.locator("a").get_attribute("href").startswith("/")
    box.fill("Совпадающие имена")
    box.press("Enter")
    active.get_by_text("Второй", exact=True).wait_for()
    page.evaluate("""() => {
        const send=(type,call_id,text)=>push({type,name:'test:read',call_id,text})
        send('start','a','Вход А')
        send('start','b','Вход Б')
        send('log','a','Журнал А')
        send('log','b','Журнал Б')
        send('tool','b','Результат Б')
        send('tool','a','Результат А')
        finish()
    }""")
    page.locator("article[data-live]").wait_for(state="detached")
    page.wait_for_timeout(350)
    y = last.locator(".traceToggle").bounding_box()["y"]
    last.locator(".traceToggle").click()
    page.wait_for_timeout(300)
    assert abs(last.locator(".traceToggle").bounding_box()["y"] - y) <= 1
    assert last.locator(".stageTitle").count() == 2
    for i, letter in [(1, "Б"), (0, "А")]:
        if i == 0:
            last.locator(".stageTitle").first.click()
        contents = last.locator(".stageBody").inner_text()
        assert all(
            prefix + letter in contents for prefix in ("Вход ", "Журнал ", "Результат ")
        ), contents
        assert contents.count("Журнал ") == 1, contents

    box.fill("Большой блок")
    box.press("Enter")
    active.get_by_text("Второй", exact=True).wait_for()
    code = "print('ок')\n" + "#" * 1010 + "✨🚀\nprint('<tag>')"
    page.evaluate(r"""s=>push({type:'replace',text:'~~~python\n'+s})""", code)
    active.locator(".code pre code span").first.wait_for()
    assert active.locator(".code pre").text_content() == code
    page.evaluate(r"""()=>push({type:'delta',text:'\n~~~\n\n~~~\nнет метки'})""")
    active.locator(".code pre").nth(1).wait_for()
    assert active.locator(".code pre").nth(1).text_content() == "нет метки"
    page.evaluate(r"""()=>{push({type:'delta',text:'\n~~~'});finish()}""")
    page.locator("article[data-live]").wait_for(state="detached")
    assert last.locator(".code pre").all_text_contents() == [code, "нет метки"]


def main():
    directory = Path(sys.argv[1] if len(sys.argv) > 1 else "frontend/dist").resolve()
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Static, directory=str(directory))
    )
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            samples = []
            for i in range(4):
                page = browser.new_page(viewport={"width": 1876, "height": 950})
                page.add_init_script(STUB)
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.locator(".item button").first.click()
                page.locator("article").nth(119).wait_for(state="attached")
                page.locator(".composer textarea").fill("Тест")
                page.wait_for_timeout(900)
                cdp = page.context.new_cdp_session(page)
                cdp.send("Performance.enable")

                def metrics():
                    return {
                        m["name"]: m["value"]
                        for m in cdp.send("Performance.getMetrics")["metrics"]
                    }

                before = metrics()
                result = page.evaluate(RUN, i == 3)
                after = metrics()
                for key in [
                    "ScriptDuration",
                    "LayoutDuration",
                    "RecalcStyleDuration",
                    "TaskDuration",
                ]:
                    result[key] = (after[key] - before[key]) * 1000
                print(
                    "ручная прокрутка" if i == 3 else i + 1,
                    {k: round(v, 1) for k, v in result.items()},
                    flush=True,
                )
                if len(sys.argv) == 1:
                    assert abs(result["drift"]) <= 1, result
                    assert result["retained"], result
                    if i == 3:
                        page.set_default_timeout(5000)
                        check_stream(page)
                if i < 3:
                    samples.append(result)
                page.close()
            print(
                "Медианы",
                json.dumps(
                    {k: round(median(x[k] for x in samples), 1) for k in samples[0]}
                ),
            )
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
