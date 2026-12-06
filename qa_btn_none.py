"""单独验证「都不是，我自己挑」入口：前端注入一个 clarify 事件，纯 UI 行为测试。"""
from playwright.sync_api import sync_playwright
import json
CHROME = r"C:\Users\Sinner\.box-agent-kanshan\browsers\chromium-1226\chrome-win64\chrome.exe"
NO = "*,*::before,*::after{animation:none!important;transition:none!important}"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME)
    pg = b.new_page(viewport={"width": 1180, "height": 900})
    errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    pg.goto("http://127.0.0.1:8155/", wait_until="networkidle")
    # 直接驱动渲染函数，模拟服务端下发 clarify（不消耗接口额度）
    pg.evaluate("""() => {
      const cands = [
        {name:'地瓜', family:'薯类', confidence:0.47, hits:5, top_vote:9,
         sample:'东北的地瓜也分好几种，干瓤的、稀瓤的', author:'某答主',
         top_url:'https://www.zhihu.com/question/459855851'},
        {name:'砂糖橘', family:'柑橘', confidence:0.40, hits:5, top_vote:19,
         sample:'冬天街头烤橘子', author:'答主B', top_url:'https://www.zhihu.com/question/1'},
        {name:'橘子', family:'柑橘', confidence:0.18, hits:5, top_vote:2,
         sample:'烤橘子做法', author:'答主C', top_url:'https://www.zhihu.com/question/2'},
        {name:'山药', family:'薯类', confidence:0.06, hits:3, top_vote:1,
         sample:'山药的吃法', author:'答主D', top_url:'https://www.zhihu.com/question/3'}
      ];
      window.__renderCandidates(cands);
      window.__renderClarify({question:'剥开外皮后，里面是一整块能拉丝的软瓤，还是一瓣一瓣分开的果肉？',
                              options:['一整块软瓤、会流糖稀','一瓣一瓣的果肉']});
    }""")
    pg.wait_for_timeout(600)
    before = {
      "clarify_visible": pg.evaluate("!document.getElementById('screen-clarify').hidden"),
      "btn_visible": pg.evaluate("!!document.getElementById('btn-none').offsetParent"),
      "btn_text": pg.text_content("#btn-none"),
      "opts": pg.evaluate("[...document.querySelectorAll('.opt-btn')].map(b=>b.textContent)"),
      "cand_count": pg.evaluate("document.querySelectorAll('.cand').length"),
    }
    print("点击前:", json.dumps(before, ensure_ascii=False))
    pg.add_style_tag(content=NO); pg.wait_for_timeout(300)
    pg.screenshot(path="qa/shot-5-clarify-crossfamily.png", full_page=True)
    pg.click("#btn-none"); pg.wait_for_timeout(800)
    after = {
      "clarify_hidden": pg.evaluate("document.getElementById('screen-clarify').hidden"),
      "cands_visible": pg.evaluate("!document.getElementById('screen-cands').hidden"),
      "tip_shown": pg.evaluate("!!document.querySelector('.cand-all-tip')"),
      "tip_text": pg.evaluate("document.querySelector('.cand-all-tip')?.textContent || ''"),
      "cand_count": pg.evaluate("document.querySelectorAll('.cand').length"),
    }
    print("点击后:", json.dumps(after, ensure_ascii=False))
    pg.add_style_tag(content=NO); pg.wait_for_timeout(300)
    pg.screenshot(path="qa/shot-6-pick-myself.png", full_page=True)
    print("控制台错误:", errs)
    b.close()
