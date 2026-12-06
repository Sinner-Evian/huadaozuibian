"""阶段 3 验收脚本：跑通快/慢两条路径，截四屏，收集控制台报错。

复用已安装的 Chromium，不额外下载浏览器。
用法：python qa_shots.py http://127.0.0.1:8099
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099"
CHROME = (r"C:\Users\Sinner\.box-agent-kanshan\browsers"
          r"\chromium-1226\chrome-win64\chrome.exe")
OUT = Path("qa")
OUT.mkdir(exist_ok=True)

FAST = "街边铁桶里烤的，黄瓤，掰开流糖稀"
SLOW = "冬天东北街头卖的，橘色，皮坑坑洼洼不规整，烤着吃，有的干有的稀"

NO_ANIM = "*,*::before,*::after{animation:none !important;transition:none !important}"


def new_page(browser):
    page = browser.new_page(viewport={"width": 1180, "height": 900})
    errs = []
    page.on("console", lambda m: errs.append(f"[{m.type}] {m.text}")
            if m.type in ("error", "warning") else None)
    page.on("pageerror", lambda e: errs.append(f"[pageerror] {e}"))
    return page, errs


def wait_screen(page, sel, timeout=120):
    """等屏幕显示。对知识卡额外等区块渲染完成，避免读到半成品 DOM。"""
    end = time.time() + timeout
    while time.time() < end:
        if page.evaluate(f"!document.querySelector('{sel}').hidden"):
            if sel == "#screen-card":
                for _ in range(20):
                    if page.evaluate("document.querySelectorAll('.block').length > 0"):
                        break
                    page.wait_for_timeout(200)
            return True
        page.wait_for_timeout(400)
    return False


def wait_any(page, sels, timeout=120):
    """等多个屏幕中任意一个出现。"""
    end = time.time() + timeout
    while time.time() < end:
        for sel in sels:
            if page.evaluate(f"!document.querySelector('{sel}').hidden"):
                if sel == "#screen-card":
                    for _ in range(20):
                        if page.evaluate("document.querySelectorAll('.block').length > 0"):
                            break
                        page.wait_for_timeout(200)
                return True
        page.wait_for_timeout(400)
    return False


def shot(page, name):
    page.add_style_tag(content=NO_ANIM)
    page.wait_for_timeout(350)
    page.screenshot(path=str(OUT / name), full_page=True)
    print(f"    截图 {name}")


def run():
    report = {}
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME)

        # ── S1 输入屏 ──
        page, errs = new_page(browser)
        page.goto(BASE, wait_until="networkidle")
        shot(page, "shot-1-input.png")
        report["screen1_errs"] = list(errs)

        # ── 快路径：一步出卡 ──
        print("\n[快路径]", FAST)
        page.wait_for_function("typeof window.EventSource === 'function'")
        page.fill("#query", FAST)
        t0 = time.time()
        page.click("#btn-ask")

        cand_at = None
        end = time.time() + 120
        while time.time() < end:
            if page.evaluate("document.querySelectorAll('.cand').length > 0"):
                cand_at = time.time() - t0
                break
            page.wait_for_timeout(250)
        print(f"    候选可见 {cand_at:.1f}s" if cand_at else "    候选未出现")

        ok = wait_screen(page, "#screen-card")
        fast_total = time.time() - t0
        print(f"    出卡 {fast_total:.1f}s  ok={ok}")
        shot(page, "shot-2-fast-card.png")

        report["fast"] = {
            "cand_visible_sec": round(cand_at, 1) if cand_at else None,
            "total_sec": round(fast_total, 1),
            "card_name": page.text_content("#card-name"),
            "aliases": page.text_content("#card-aliases"),
            "blocks": page.evaluate("document.querySelectorAll('.block').length"),
            "rows": page.evaluate("document.querySelectorAll('.row').length"),
            "sources": page.evaluate("document.querySelectorAll('#source-list li').length"),
            "meta": page.text_content("#card-meta"),
            "errs": list(errs),
        }
        page.close()

        # ── 慢路径：触发追问 ──
        print("\n[慢路径]", SLOW)
        page, errs2 = new_page(browser)
        page.goto(BASE, wait_until="networkidle")
        page.wait_for_function("typeof window.EventSource === 'function'")
        page.fill("#query", SLOW)
        t1 = time.time()
        page.click("#btn-ask")

        got = wait_any(page, ["#screen-clarify", "#screen-card"])
        slow_q1 = time.time() - t1
        landed = page.evaluate(
            "!document.getElementById('screen-clarify').hidden ? 'clarify'"
            " : (!document.getElementById('screen-card').hidden ? 'card' : 'none')")
        print(f"    首屏落点={landed}  用时 {slow_q1:.1f}s  ok={got}")
        q_text = page.text_content("#clarify-q") if landed == "clarify" else ""
        opts = page.evaluate(
            "[...document.querySelectorAll('.opt-btn')].map(b=>b.textContent)")
        print(f"    问题：{q_text}")
        print(f"    选项：{opts}")
        shot(page, "shot-3-clarify.png")

        # 选第一个选项（演示脚本里的「整颗带皮烤」位），继续出卡
        picked = opts[0] if opts else ""
        t2 = time.time()
        if picked:
            page.click(".opt-btn")
            ok2 = wait_screen(page, "#screen-card")
        else:
            ok2 = landed == "card"
        slow_q2 = time.time() - t2
        print(f"    选「{picked}」后出卡 {slow_q2:.1f}s  ok={ok2}")
        shot(page, "shot-4-slow-card.png")

        report["slow"] = {
            "clarify_sec": round(slow_q1, 1),
            "clarify_question": q_text,
            "options": opts,
            "picked": picked,
            "card_sec": round(slow_q2, 1),
            "total_sec": round(slow_q1 + slow_q2, 1),
            "card_name": page.text_content("#card-name") if ok2 else "",
            "aliases": page.text_content("#card-aliases") if ok2 else "",
            "blocks": page.evaluate("document.querySelectorAll('.block').length"),
            "sources": page.evaluate("document.querySelectorAll('#source-list li').length"),
            "meta": page.text_content("#card-meta") if ok2 else "",
            "errs": list(errs2),
        }
        page.close()
        browser.close()

    print("\n" + "=" * 60)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    (OUT / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    run()
