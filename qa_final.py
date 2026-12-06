from playwright.sync_api import sync_playwright
import time
CHROME = r"C:\Users\Sinner\.box-agent-kanshan\browsers\chromium-1226\chrome-win64\chrome.exe"
NO = "*,*::before,*::after{animation:none!important;transition:none!important}"
JS_HIDDEN = "document.getElementById('stage-box').hidden"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME)
    pg = b.new_page(viewport={"width": 1180, "height": 900})
    errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto("http://127.0.0.1:8144/", wait_until="networkidle")
    pg.add_style_tag(content=NO); pg.wait_for_timeout(300)
    pg.screenshot(path="qa/shot-1-input.png", full_page=True)
    print("图1 输入屏 OK | 加载条隐藏:", pg.evaluate(JS_HIDDEN))
    pg.wait_for_function("typeof window.EventSource==='function'")
    pg.fill("#query", "街边铁桶里烤的，黄瓤，掰开流糖稀")
    t = time.time(); pg.click("#btn-ask")
    for _ in range(170):
        if pg.evaluate("!document.getElementById('screen-card').hidden && document.querySelectorAll('.block').length>0"):
            break
        pg.wait_for_timeout(400)
    el = time.time() - t
    pg.add_style_tag(content=NO); pg.wait_for_timeout(400)
    pg.screenshot(path="qa/shot-2-fast-card.png", full_page=True)
    print("图2 快路径  %.1fs | name=%s | 加载条隐藏=%s" % (el, pg.text_content("#card-name"), pg.evaluate(JS_HIDDEN)))
    print("  区块:", pg.evaluate("document.querySelectorAll('.block').length"),
          "行:", pg.evaluate("document.querySelectorAll('.row').length"),
          "出处:", pg.evaluate("document.querySelectorAll('#source-list li').length"))
    print("  meta:", pg.text_content("#card-meta"))
    print("  控制台错误:", errs)
    b.close()
