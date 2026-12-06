"""定位浏览器 vs 后端耗时差异：记录前端每次 EventSource 的开闭与服务端请求数。"""
from playwright.sync_api import sync_playwright
import time, json
CHROME = r"C:\Users\Sinner\.box-agent-kanshan\browsers\chromium-1226\chrome-win64\chrome.exe"
SLOW = "冬天东北街头卖的，橘色，皮坑坑洼洼不规整，烤着吃，有的干有的稀"
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=CHROME)
    pg = b.new_page(viewport={"width": 1180, "height": 900})
    reqs = []
    pg.on("request", lambda r: reqs.append((round(time.time(), 2), "REQ", r.url.split("?")[0].split("/")[-1])))
    pg.goto("http://127.0.0.1:8166/", wait_until="networkidle")
    pg.evaluate("""() => { window.__log=[];
      const OE=window.EventSource;
      window.EventSource=function(u){ const es=new OE(u);
        window.__log.push([performance.now(),'OPEN',u.includes('chosen')?'chosen':'ask']);
        const oc=es.close.bind(es);
        es.close=function(){ window.__log.push([performance.now(),'CLOSE','']); return oc(); };
        es.addEventListener('message',e=>{try{window.__log.push([performance.now(),'MSG',JSON.parse(e.data).type])}catch(_){}} );
        return es; };
    }""")
    pg.fill("#query", SLOW)
    t0 = time.time(); pg.click("#btn-ask")
    for _ in range(200):
        if pg.evaluate("!document.getElementById('screen-clarify').hidden || (!document.getElementById('screen-card').hidden && document.querySelectorAll('.block').length>0)"):
            break
        pg.wait_for_timeout(300)
    print(f"第1次请求落地 {time.time()-t0:.1f}s")
    log1 = pg.evaluate("window.__log")
    base = log1[0][0] if log1 else 0
    for t, k, v in log1: print(f"   {(t-base)/1000:6.1f}s {k:6s} {v}")

    # 点候选触发第二次
    if pg.evaluate("document.querySelectorAll('.cand').length>0"):
        pg.evaluate("window.__log=[]")
        t1 = time.time(); pg.click(".cand >> nth=0")
        for _ in range(220):
            if pg.evaluate("!document.getElementById('screen-card').hidden && document.querySelectorAll('.block').length>0"): break
            pg.wait_for_timeout(300)
        el2 = time.time()-t1
        print(f"\n第2次(点候选)出卡 {el2:.1f}s")
        log2 = pg.evaluate("window.__log")
        base2 = log2[0][0] if log2 else 0
        for t, k, v in log2: print(f"   {(t-base2)/1000:6.1f}s {k:6s} {v}")
        print("\n前端 /api/stream 请求次数:", sum(1 for r in reqs if r[2]=="stream"))
    b.close()
