"""四个新品类验收：歌 / 文件 / 记忆 / 物体。

额度纪律（强制）：
  - 默认走 data/demo_<品类>.json 缓存回放，不打接口
  - 打真实接口必须显式 --live
  - 每个品类最多真跑 2 次，失败不重试，直接报失败点
  - 每次 --live 运行前先查 quota

用法：
  python qa_categories.py                 # 缓存回放，零额度
  python qa_categories.py --live          # 真跑全部 4 个品类
  python qa_categories.py --live song     # 只真跑某一个
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core.pipeline import ask  # noqa: E402

CLI = (r"C:\Users\Sinner\.box-agent-kanshan\cli\zhihu"
       r"\current\zhihu-cli.exe")
DATA = Path("data")

CASES = {
    "song":   ("歌",   "毕业典礼放的，节奏慢，男生唱的，歌词里有青春两个字"),
    "file":   ("文件", "写了宠物条款的租房合同模板"),
    "memory": ("记忆", "小时候看的动画片，主角是一只戴帽子的猫"),
    "object": ("物体", "奶奶辈用的，夹头发的，金属的，黑色的"),
}

BLOCKS = ("regions", "varieties", "insider", "debates", "crosslang")


def check_quota() -> dict:
    """运行前先查额度。"""
    out = subprocess.run([CLI, "quota"], capture_output=True, text=True, timeout=60)
    data = json.loads(out.stdout)["Data"]
    q = {d["APIID"]: d["RemainingQuota"] for d in data}
    print(f"[quota] 直答 {q.get('zhida_openai')}/100  "
          f"知乎搜索 {q.get('zhihu_search')}  全网 {q.get('global_search')}")
    return q


def verdict(res: dict) -> dict:
    """判定一张卡是否合格，并指出卡在哪一步。"""
    card = res.get("card") or {}
    cands = res.get("candidates") or []
    meta = res.get("meta") or {}
    srcs = [s for s in (card.get("sources") or []) if s.get("url")]
    nonempty = [b for b in BLOCKS if card.get(b)]

    if not cands:
        stage = "候选没生成"
    elif meta.get("need_clarify"):
        stage = "停在追问（未出卡）"
    elif not srcs:
        stage = "检索无结果"
    elif not nonempty:
        stage = "成卡空"
    else:
        stage = "OK"

    return {
        "ok": (stage == "OK" and len(srcs) >= 3 and bool(card.get("crosslang"))),
        "stage": stage,
        "name": card.get("name", ""),
        "sources": len(srcs),
        "crosslang": len(card.get("crosslang") or []),
        "blocks": {b: len(card.get(b) or []) for b in BLOCKS},
        "elapsed": meta.get("elapsed_sec"),
        "api_calls": meta.get("api_calls"),
        "warnings": meta.get("warnings") or [],
    }


async def run_live(key: str, label: str, query: str, max_tries: int = 2) -> dict:
    """真跑。最多 2 次，失败不重试第三次。"""
    last = None
    for attempt in range(1, max_tries + 1):
        print(f"\n--- [{label}] 第 {attempt}/{max_tries} 次 ---")
        print(f"    {query}")
        try:
            res = await ask(query, use_cache=False)
        except Exception as exc:
            print(f"    异常：{exc}")
            last = {"ok": False, "stage": f"请求异常：{exc}"}
            continue

        v = verdict(res)
        last = v
        print(f"    判定={v['stage']}  name={v['name']!r}  出处={v['sources']}"
              f"  crosslang={v['crosslang']}  耗时={v['elapsed']}s  api={v['api_calls']}")
        print(f"    区块={v['blocks']}")
        if v["warnings"]:
            for w in v["warnings"][:2]:
                print(f"    warn: {w[:110]}")
        if v["ok"]:
            DATA.mkdir(exist_ok=True)
            out = DATA / f"demo_{key}.json"
            out.write_text(json.dumps(res, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            print(f"    已保存 {out}")
            return v
        if attempt < max_tries:
            print("    不合格，冷却 60s 后再试一次")
            await asyncio.sleep(60)
    return last or {"ok": False, "stage": "未知"}


def run_replay(key: str, label: str) -> dict:
    """缓存回放，零额度。"""
    f = DATA / f"demo_{key}.json"
    if not f.is_file():
        print(f"[{label}] 无缓存 {f}，跳过（用 --live 生成）")
        return {"ok": False, "stage": "无缓存文件"}
    res = json.loads(f.read_text(encoding="utf-8"))
    v = verdict(res)
    print(f"[{label}] 回放 name={v['name']!r} 出处={v['sources']} "
          f"crosslang={v['crosslang']} 区块={v['blocks']} → {v['stage']}")
    return v


async def main() -> None:
    live = "--live" in sys.argv
    picks = [a for a in sys.argv[1:] if not a.startswith("--")]
    keys = picks or list(CASES)

    if live:
        check_quota()

    report = {}
    for k in keys:
        if k not in CASES:
            continue
        label, query = CASES[k]
        report[k] = (await run_live(k, label, query)) if live else run_replay(k, label)
        if live and k != keys[-1]:
            print("    冷却 60s 再跑下一个品类")
            await asyncio.sleep(60)

    print("\n" + "=" * 62)
    for k, v in report.items():
        mark = "通过" if v.get("ok") else "未通过"
        print(f"  {CASES[k][0]:4s} {mark:4s}  {v.get('stage')}  "
              f"name={v.get('name', '')!r} 出处={v.get('sources', 0)} "
              f"crosslang={v.get('crosslang', 0)}")
    if live:
        check_quota()
    (DATA / "report-categories.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
