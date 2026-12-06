"""只跑慢路径（追问链路），单独验收并截图。"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8133"
CHROME = (r"C:\Users\Sinner\.box-agent-kanshan\browsers"
          r"\chromium-1226\chrome-win64\chrome.exe")
OUT = Path("qa")
OUT.mkdir(exist_ok=True)

SLOW = "冬天东北街头卖的，橘色，皮坑坑洼洼不规整，烤着吃，有的干有的稀"
NO_ANIM = "*,*::before,*::after{animation:none !important;transition:none !important}"


def shot(page, name):
    page.add_style_tag(content=NO_ANIM)
    page.wait_for_timeout(350)
    page.screenshot(path=str(OUT / name), full_page=True)
    print(f"    截图 {name}")


def wait_any(page, sels, timeout=150):
    end = time.time() + timeout
    while time.time() < end:
        for sel in sels:
            if page.evaluate(f"!document.querySelector('{sel}').hidden"):
                if sel == "#screen-card":
                    for _ in range(25):
                        if page.evaluate("document.querySelectorAll('.block').length>0"):
                            break
                        page.wait_for_timeout(200)
                return sel
        page.wait_for_timeout(400)
    return ""


def run():
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=CHROME)
        page = b.new_page(viewport={"width": 1180, "height": 900})
        errs = []
        page.on("console", lambda m: errs.append(f"[{m.type}] {m.text}")
                if m.type == "error" else None)
        page.on("pageerror", lambda e: errs.append(f"[pageerror] {e}"))

        page.goto(BASE, wait_until="networkidle")
        page.wait_for_function("typeof window.EventSource === 'function'")
        page.fill("#query", SLOW)

        t0 = time.time()
        page.click("#btn-ask")
        landed = wait_any(page, ["#screen-clarify", "#screen-card"])
        t_clarify = time.time() - t0
        print(f"    首屏落点={landed}  {t_clarify:.1f}s")

        q = page.text_content("#clarify-q") if landed == "#screen-clarify" else ""
        opts = page.evaluate(
            "[...document.querySelectorAll('.opt-btn')].map(b=>b.textContent)")
        print(f"    问题：{q}")
        print(f"    选项：{opts}")
        shot(page, "shot-3-clarify.png")

        picked, t_card = "", 0.0
        if opts:
            # 选"烤薯类/整块软瓤"那一项（演示脚本里的地瓜出口）
            idx = next((i for i, o in enumerate(opts)
                        if any(k in o for k in ("薯", "瓤", "地瓜", "整颗", "整个"))), 0)
            picked = opts[idx]
            t1 = time.time()
            page.click(f".opt-btn >> nth={idx}")
            wait_any(page, ["#screen-card"])
            t_card = time.time() - t1
        shot(page, "shot-4-slow-card.png")

        rep = {
            "clarify_sec": round(t_clarify, 1),
            "question": q,
            "options": opts,
            "picked": picked,
            "card_sec": round(t_card, 1),
            "total_sec": round(t_clarify + t_card, 1),
            "card_name": page.text_content("#card-name"),
            "aliases": page.text_content("#card-aliases"),
            "blocks": page.evaluate("document.querySelectorAll('.block').length"),
            "rows": page.evaluate("document.querySelectorAll('.row').length"),
            "sources": page.evaluate("document.querySelectorAll('#source-list li').length"),
            "meta": page.text_content("#card-meta"),
            "errs": errs,
        }
        print(json.dumps(rep, ensure_ascii=False, indent=2))
        (OUT / "report-slow.json").write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        b.close()


if __name__ == "__main__":
    run()
