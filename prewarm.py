"""缓存预热与演示前自检。

模式：
  python prewarm.py --check                只校验缓存，不打任何接口（演示前必跑）
  python prewarm.py --live                 对 5 个品类各跑一次，落盘 data/demo_*.json
  python prewarm.py --check --exclude song 排除某品类后再判定（品类被砍时用）
  python prewarm.py --drop gadi            只清该品类运行时缓存（录屏半预热用）

三档判定：
  饱满  >= 4 块非空 且 出处 >= 10   —— 可做主演示镜头
  可用  >= 3 块非空 且 出处 >= 8    —— 可做快切镜头
  不合格 其余                        —— 门禁只拦这一档

无论哪一档，以下硬性前提都必须满足，否则直接判不合格：
  缓存文件存在 / JSON 可解析 / 出处链接全部非空 / card.block_labels 齐全

额度纪律：--check 零消耗；--live 每品类一次，前后各查一次 quota。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from core import schemas  # noqa: E402
from core.pipeline import ask  # noqa: E402

CLI = (r"C:\Users\Sinner\.box-agent-kanshan\cli\zhihu"
       r"\current\zhihu-cli.exe")
DATA = Path("data")
BLOCKS = schemas.BLOCK_KEYS

# 五个品类的标准演示输入
#
# 注意 gadi 与 gadi_slow 的分工：
#   gadi      —— 无歧义输入，一步出卡，对应 M2 快路径主镜头
#   gadi_slow —— 歧义原句，会触发追问，对应 M4 追问镜头的第一步
# 两条都要预热，否则 --live 会互相覆盖，录屏时缺一个。
CASES: dict[str, tuple[str, str, str]] = {
    "gadi":   ("食物", "food",   "街边铁桶里烤的，黄瓤，掰开流糖稀"),
    "gadi_slow": ("食物歧义", "food",
                  "冬天东北街头卖的，橘色，皮坑坑洼洼不规整，烤着吃，有的干有的稀"),
    "object": ("物体", "object", "奶奶辈用的，夹头发的，金属的，黑色的"),
    "memory": ("记忆", "media",  "小时候看的动画片，主角是一只戴帽子的猫"),
    "file":   ("文件", "doc",    "写了宠物条款的租房合同模板"),
    "song":   ("歌",   "music",  "毕业典礼放的，节奏慢，男生唱的，歌词里有青春两个字"),
    "person": ("人物", "person",
               "演过一部古装剧里那个身体很弱、总在密室里出主意的谋士，说话慢条斯理的男演员"),
    "symptom": ("身体", "symptom",
                "右下边的肚子一阵一阵地疼，按下去再松手会更疼，还有点想吐"),
}

MIN_SOURCES = 3

# 三档判定阈值：(区块数下限, 出处数下限)
GRADE_RICH = (4, 10)    # 饱满 —— 可做主演示镜头
GRADE_OK = (3, 8)       # 可用 —— 可做快切镜头
# 其余为不合格，门禁只拦这一档


def grade(filled: int, sources: int) -> str:
    """三档判定。调用前需确保硬性前提（文件存在、链接非空、标签齐全）已通过。"""
    if filled >= GRADE_RICH[0] and sources >= GRADE_RICH[1]:
        return "饱满"
    if filled >= GRADE_OK[0] and sources >= GRADE_OK[1]:
        return "可用"
    return "不合格"


def quota() -> dict[str, int]:
    out = subprocess.run([CLI, "quota"], capture_output=True, text=True, timeout=60)
    return {d["APIID"]: d["RemainingQuota"] for d in json.loads(out.stdout)["Data"]}


def inspect(key: str) -> dict:
    """只读校验一个品类的缓存，不打接口。"""
    f = DATA / f"demo_{key}.json"
    row = {"key": key, "file": f.name, "exists": f.is_file(),
           "filled": 0, "sources": 0, "crosslang": 0,
           "labels_ok": False, "name": "", "category": "",
           "grade": "不合格", "ok": False, "why": ""}
    if not row["exists"]:
        row["why"] = "缓存文件不存在"
        return row

    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except ValueError as exc:
        row["why"] = f"JSON 损坏：{exc}"
        return row

    card = d.get("card") or {}
    row["name"] = card.get("name", "")
    row["category"] = card.get("category", "")
    row["filled"] = sum(1 for b in BLOCKS if card.get(b))
    row["crosslang"] = len(card.get("crosslang") or [])

    srcs = card.get("sources") or []
    with_url = [s for s in srcs if s.get("url")]
    row["sources"] = len(with_url)

    bl = card.get("block_labels") or {}
    row["labels_ok"] = (set(bl) == set(BLOCKS)
                        and all({"label", "icon"} <= set(v) for v in bl.values()))

    # 硬性前提：任一不满足直接判不合格，不进入三档
    blockers = []
    if len(with_url) != len(srcs):
        blockers.append(f"{len(srcs) - len(with_url)} 条出处无链接")
    if not row["labels_ok"]:
        blockers.append("block_labels 缺失")
    if blockers:
        row["why"] = "；".join(blockers)
        return row

    row["grade"] = grade(row["filled"], row["sources"])
    row["ok"] = row["grade"] != "不合格"
    if row["ok"]:
        hint = "可做主演示" if row["grade"] == "饱满" else "建议作快切镜头"
        row["why"] = hint
    else:
        row["why"] = (f"区块 {row['filled']}/5、出处 {row['sources']} "
                      f"未达可用门槛（需 ≥{GRADE_OK[0]} 块且 ≥{GRADE_OK[1]} 条）")
    return row


def table(rows: list[dict], excluded: list[str] | None = None) -> bool:
    """打印状态表。门禁只拦「不合格」，被 --exclude 排除的品类不参与判定。"""
    excluded = excluded or []
    print()
    print("  品类       缓存文件              品类key  区块  出处  跨语言  标签  判定")
    print("  " + "-" * 78)
    all_ok = True
    for r in rows:
        label = CASES[r["key"]][0]
        if r["key"] in excluded:
            print(f"  {label:<8s} {r['file']:20s} {'-':7s} "
                  f"  -     -     -      -   已排除")
            continue
        print(f"  {label:<8s} {r['file']:20s} {r['category'] or '-':7s} "
              f"{r['filled']}/5   {r['sources']:3d}   {r['crosslang']:3d}"
              f"    {'✓' if r['labels_ok'] else '✗'}   {r['grade']}")
        print(f"            └─ {r['why']}")
        all_ok &= r["ok"]
    print("  " + "-" * 78)

    graded = [r for r in rows if r["key"] not in excluded]
    rich = sum(1 for r in graded if r["grade"] == "饱满")
    okc = sum(1 for r in graded if r["grade"] == "可用")
    bad = [CASES[r["key"]][0] for r in graded if r["grade"] == "不合格"]
    print(f"  统计：饱满 {rich} · 可用 {okc} · 不合格 {len(bad)}"
          + (f"（{'、'.join(bad)}）" if bad else ""))
    if excluded:
        print(f"  已排除：{'、'.join(CASES[k][0] for k in excluded if k in CASES)}")
    print(f"  总判定：{'通过，可以录屏' if all_ok else '存在不合格项，禁止录屏'}")
    return all_ok


async def warm(keys: list[str]) -> None:
    q0 = quota()
    print(f"[quota 开始] 直答 {q0.get('zhida_openai')}  "
          f"知乎搜索 {q0.get('zhihu_search')}  全网 {q0.get('global_search')}")

    DATA.mkdir(exist_ok=True)
    for i, key in enumerate(keys):
        label, _, query = CASES[key]
        print(f"\n--- [{label}] {query}")
        try:
            res = await ask(query, use_cache=False)
        except Exception as exc:
            print(f"    失败：{exc}")
            continue

        meta = res.get("meta") or {}
        if meta.get("need_clarify"):
            print(f"    停在追问，选项={(res.get('clarify') or {}).get('options')}")
            print("    （演示走两步：输入→追问→选项；或改用无歧义输入）")
        out = DATA / f"demo_{key}.json"
        out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        card = res.get("card") or {}
        print(f"    name={card.get('name')!r} 区块="
              f"{sum(1 for b in BLOCKS if card.get(b))}/5 "
              f"出处={len([s for s in (card.get('sources') or []) if s.get('url')])} "
              f"耗时={meta.get('elapsed_sec')}s api={meta.get('api_calls')}")
        print(f"    已写入 {out}")

        if i < len(keys) - 1:
            print("    冷却 60s（避开直答频率限制）")
            await asyncio.sleep(60)

    q1 = quota()
    used = q0.get("zhida_openai", 0) - q1.get("zhida_openai", 0)
    print(f"\n[quota 结束] 直答 {q1.get('zhida_openai')}（本次消耗 {used} 次）")


def drop_cache(keys: list[str]) -> int:
    """只清除指定品类的运行时缓存，其余保留。

    用于录屏「半预热」流程：先真跑验证通过，录屏前把该条缓存清掉，
    录屏时现场真跑，既保证一定能成，又能拍到渐进渲染全过程。
    """
    from core import cache
    n = 0
    for key in keys:
        f = DATA / f"demo_{key}.json"
        if not f.is_file():
            print(f"  [{key}] 无 demo 文件，跳过")
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        if cache.drop(d["query"], d.get("lang", "zh"), ""):
            print(f"  [{key}] 运行时缓存已清除 ——「{d['query'][:22]}」将走实时检索")
            n += 1
        else:
            print(f"  [{key}] 运行时缓存本就不存在")
    return n


# 需要两步演示的品类：先出追问，用户选完才出卡。
# 这类缓存必须同时种两条：无后缀=追问响应，chosen=<选项>=成卡响应。
# 只种一条的话，演示要么看不到追问，要么点选项后要等 18 秒实时检索。
TWO_STEP = {"song", "gadi_slow", "memory"}


def _step1_payload(d: dict) -> dict:
    """由两步响应生成「只到追问」的版本，避免前端拿到成品卡。"""
    cat = schemas.normalize((d.get("card") or {}).get("category"))
    empty = {"name": "", "aliases": [], "regions": [], "varieties": [],
             "insider": [], "debates": [], "crosslang": [], "sources": [],
             "category": cat, "block_labels": schemas.block_labels(cat)}
    return {**d, "card": empty,
            "meta": {**(d.get("meta") or {}), "need_clarify": True}}


def load_into_cache(excluded: list[str] | None = None) -> int:
    """把 demo_*.json 写进运行时缓存，让演示首屏直接命中。"""
    from core import cache
    excluded = excluded or []
    n = 0
    for key in CASES:
        if key in excluded:
            continue
        f = DATA / f"demo_{key}.json"
        if not f.is_file():
            continue
        d = json.loads(f.read_text(encoding="utf-8"))
        lang = d.get("lang", "zh")
        clarify = d.get("clarify") or {}
        chosen = (d.get("meta") or {}).get("chosen", "")
        if key in TWO_STEP and clarify.get("options"):
            chosen = chosen or clarify["options"][0]
            cache.set(d["query"], _step1_payload(d), lang, "")
            cache.set(d["query"], d, lang, f"chosen={chosen}")
        else:
            cache.set(d["query"], d, lang, "")
        n += 1
    return n


def parse_exclude(args: list[str]) -> list[str]:
    """支持 --exclude song 与 --exclude=song，可重复、可逗号分隔。"""
    out: list[str] = []
    for i, a in enumerate(args):
        if a == "--exclude" and i + 1 < len(args):
            out += [x.strip() for x in args[i + 1].split(",")]
        elif a.startswith("--exclude="):
            out += [x.strip() for x in a.split("=", 1)[1].split(",")]
    unknown = [k for k in out if k not in CASES]
    if unknown:
        print(f"  [警告] --exclude 中有未知品类：{unknown}，可选：{list(CASES)}")
    return [k for k in out if k in CASES]


def main() -> int:
    args = sys.argv[1:]
    live = "--live" in args
    excluded = parse_exclude(args)

    # --drop：只清指定品类的运行时缓存，demo 文件保留，不触发门禁判定
    if "--drop" in args:
        targets = [a for a in args[args.index("--drop") + 1:]
                   if not a.startswith("--") and a in CASES]
        if not targets:
            print(f"  用法：python prewarm.py --drop <品类>，可选：{list(CASES)}")
            return 1
        n = drop_cache(targets)
        print(f"  共清除 {n} 条运行时缓存（demo_*.json 保留，可随时重新载入）")
        return 0

    # 位置参数即指定品类；要排除 --exclude 自身及其取值
    skip = set()
    for i, a in enumerate(args):
        if a == "--exclude":
            skip.add(i)
            skip.add(i + 1)
    picks = [a for i, a in enumerate(args)
             if not a.startswith("--") and i not in skip]
    keys = [k for k in (picks or CASES) if k in CASES and k not in excluded]

    if live:
        asyncio.run(warm(keys))

    rows = [inspect(k) for k in CASES]
    all_ok = table(rows, excluded)

    loaded = load_into_cache(excluded)
    print(f"  已载入运行时缓存：{loaded} 条（演示首屏直接命中）")

    (DATA / "prewarm-status.json").write_text(
        json.dumps({"rows": rows, "excluded": excluded, "passed": all_ok},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
