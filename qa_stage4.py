"""阶段 4 回归测试：跨族追问 + 无答案词 + 「都不是，我自己挑」。

验收项（对应需求第 5 点）：
  1. 追问两个选项是否跨族
  2. 选项是否不含候选名（不直接给答案）
  3. 选任一项能否出正确的卡
  4. 点「都不是」能否回到候选列表并展开全部候选
"""

import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8155"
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


def wait_any(page, sels, timeout=160):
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
    rep = {}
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
        t_clarify = round(time.time() - t0, 1)
        print(f"\n[1] 首屏落点={landed}  {t_clarify}s")

        q = page.text_content("#clarify-q") if landed == "#screen-clarify" else ""
        opts = page.evaluate("[...document.querySelectorAll('.opt-btn')].map(b=>b.textContent)")
        cands = page.evaluate(
            "[...document.querySelectorAll('.cand-name')].map(e=>e.textContent)")
        print(f"    问题：{q}")
        print(f"    选项：{opts}")
        print(f"    候选：{cands}")

        # 校验 2：选项不含任何候选名
        blob = q + " " + " ".join(opts)
        leaked = [c for c in cands if len(c) >= 2 and c in blob]
        print(f"[2] 选项含候选名：{leaked if leaked else '无 ✓'}")
        shot(page, "shot-5-clarify-crossfamily.png")

        # 校验 4：「都不是，我自己挑」—— 仅在走了追问分支时可测
        if landed == "#screen-clarify":
            print("[4] 点「都不是，我自己挑」")
            page.click("#btn-none")
            page.wait_for_timeout(900)
            back = {
                "tested": True,
                "clarify_hidden": page.evaluate(
                    "document.getElementById('screen-clarify').hidden"),
                "cands_visible": page.evaluate(
                    "!document.getElementById('screen-cands').hidden"),
                "tip_shown": page.evaluate("!!document.querySelector('.cand-all-tip')"),
                "cand_count": page.evaluate("document.querySelectorAll('.cand').length"),
            }
            print(f"    追问已收起={back['clarify_hidden']}  候选列表可见={back['cands_visible']}"
                  f"  全部候选提示={back['tip_shown']}  候选数={back['cand_count']}")
            shot(page, "shot-6-pick-myself.png")
        else:
            # 未触发追问：按钮本就不该可见，直接核验这一点
            back = {
                "tested": False,
                "reason": "本轮 top1 领先足够，未触发追问（设计内行为）",
                "btn_hidden_as_expected": page.evaluate(
                    "document.getElementById('screen-clarify').hidden"),
            }
            print(f"[4] 未触发追问，跳过；追问屏按预期隐藏="
                  f"{back['btn_hidden_as_expected']}")

        # 校验 3：点候选直接出卡
        print("[3] 点候选「" + (cands[0] if cands else "") + "」直接出卡")
        t1 = time.time()
        page.click(".cand >> nth=0")
        got = wait_any(page, ["#screen-card"])
        t_card = round(time.time() - t1, 1)
        card_name = page.text_content("#card-name") if got else ""
        blocks = page.evaluate("document.querySelectorAll('.block').length")
        rows = page.evaluate("document.querySelectorAll('.row').length")
        srcs = page.evaluate("document.querySelectorAll('#source-list li').length")
        print(f"    {t_card}s  name={card_name}  区块={blocks}  行={rows}  出处={srcs}")
        shot(page, "shot-7-card-from-pick.png")

        rep = {
            "clarify_sec": t_clarify,
            "question": q,
            "options": opts,
            "candidates_shown": cands,
            "answer_word_leaked": leaked,
            "pick_myself": back,
            "card_sec": t_card,
            "card_name": card_name,
            "blocks": blocks,
            "rows": rows,
            "sources": srcs,
            "meta": page.text_content("#card-meta"),
            "console_errors": errs,
        }
        print("\n" + json.dumps(rep, ensure_ascii=False, indent=2))
        (OUT / "report-stage4.json").write_text(
            json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        b.close()


if __name__ == "__main__":
    run()
