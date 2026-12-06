"""三个品类截图：全部走缓存回放，零接口消耗。"""
from playwright.sync_api import sync_playwright
import json, time
CHROME = r"C:\Users\Sinner\.box-agent-kanshan\browsers\chromium-1226\chrome-win64\chrome.exe"
NO = "*,*::before,*::after{animation:none!important;transition:none!important}"
CASES = [("file","文件"),("memory","记忆"),("object","物体")]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME)
    for key, label in CASES:
        d = json.load(open(f"data/demo_{key}.json", encoding="utf-8"))
        pg = b.new_page(viewport={"width":1180,"height":900})
        errs=[]; pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.on("console", lambda m: errs.append(m.text) if m.type=="error" else None)
        pg.goto("http://127.0.0.1:8166/", wait_until="networkidle")
        pg.wait_for_function("typeof window.EventSource==='function'")
        pg.fill("#query", d["query"]); t=time.time(); pg.click("#btn-ask")
        ok=False
        for _ in range(100):
            if pg.evaluate("!document.getElementById('screen-card').hidden && document.querySelectorAll('.block').length>0"):
                ok=True; break
            pg.wait_for_timeout(300)
        pg.add_style_tag(content=NO); pg.wait_for_timeout(400)
        pg.screenshot(path=f"qa/shot-cat-{key}.png", full_page=True)
        print(f"[{label}] {time.time()-t:.1f}s name={pg.text_content('#card-name')} "
              f"区块={pg.evaluate('document.querySelectorAll(\".block\").length')} "
              f"出处={pg.evaluate('document.querySelectorAll(\"#source-list li\").length')} "
              f"错误={errs} ok={ok}")
        pg.close()
    b.close()
