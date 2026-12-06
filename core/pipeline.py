"""六步编排：候选 → 证据 → 重排 → 追问 → 深度取证 → 成卡。

对应需求书第 4 节。硬性约束：
  - 卡片里的事实必须来自接口返回的 ContentText / Summary / CommentInfoList，
    模型只做归纳与排序，不补充新事实。
  - URL 只能来自接口返回的 Url 字段，取不到就留空字符串。
  - 任一接口失败只降级并记 meta.warnings，不让整个请求 500。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from datetime import datetime, timezone
from typing import Any

from . import cache, schemas
from .zhihu import (
    MODEL_FAST,
    MODEL_THINKING,
    SORT_VOTE_DESC,
    ZhihuError,
    global_search,
    parse_json_reply,
    zhida,
    zhihu_search,
)

CONFIRM_THRESHOLD = 0.6
CONFIRM_MARGIN = 0.18       # top1 领先 top2 这么多时视为已确认，无需追问
MAX_EVIDENCE_PER_CANDIDATE = 5
MAX_SNIPPET = 260
CARD_SNIPPET = 170        # 成卡片段单条上限：prompt 越短，S6 越快
MAX_CANDIDATES = 4          # 候选收敛到 4，控制 S2 调用次数与总耗时
API_CALL_BUDGET = 20        # 单次请求的接口调用上限

# 实测：知乎搜索并发 2 稳定，并发 3 即触发 30001 rate limit exceeded。
# 这里用全局信号量把并发压到 2，并对限流做退避重试，保证 S5 仍是并发执行。
_SEARCH_GATE = asyncio.Semaphore(2)
_RETRY_DELAYS = (0.8, 1.8)


async def _with_limit(coro_factory, ctx: "Ctx", label: str):
    """受控并发 + 限流退避重试。全部失败则返回 None 由调用方降级。"""
    for attempt in range(len(_RETRY_DELAYS) + 1):
        async with _SEARCH_GATE:
            ctx.api_calls += 1
            try:
                return await coro_factory()
            except ZhihuError as exc:
                if exc.code == 30001 and attempt < len(_RETRY_DELAYS):
                    delay = _RETRY_DELAYS[attempt]
                else:
                    ctx.warn(f"{label} 失败：{exc}")
                    return None
        await asyncio.sleep(delay)
    return None


# ---------------------------------------------------------------- 调用计数

class Ctx:
    """单次请求上下文：计数接口调用、收集降级告警。"""

    def __init__(self) -> None:
        self.api_calls = 0
        self.warnings: list[str] = []

    def warn(self, msg: str) -> None:
        if msg not in self.warnings:
            self.warnings.append(msg)


async def _safe_zhihu_search(ctx: Ctx, query: str, *, count: int = 5,
                             sort_by: str | None = SORT_VOTE_DESC,
                             label: str = "") -> list[dict[str, Any]]:
    """知乎搜索 + 限流退避 + 降级。失败返回空列表并记 warning。"""
    result = await _with_limit(
        lambda: zhihu_search(query, count=count, sort_by=sort_by),
        ctx, f"知乎搜索（{label or query}）",
    )
    return result if result is not None else []


async def _safe_global_search(ctx: Ctx, query: str, *, count: int = 5,
                              label: str = "") -> list[dict[str, Any]]:
    result = await _with_limit(
        lambda: global_search(query, count=count),
        ctx, f"全网搜索（{label or query}）",
    )
    return result if result is not None else []


# ---------------------------------------------------------------- S1 候选生成

_CANDIDATE_PROMPT = """用户在模糊描述一个想不起来名字的东西。它可以是物品、食物、歌曲、文件模板、影视或童年记忆、人物明星、身体不适的感觉，也可以是任何其他领域的事物。请给出 3-5 个候选，按可能性从高到低排序。

重要约束：
1. 候选之间必须是**不同的物种或品类**，禁止给出同一种东西的多个变体（例如不要同时给"烤橘子/烤砂糖橘/烤椪柑"，它们是同一类）。
2. 描述里的颜色可能指外皮，也可能指内瓤，不要只凭颜色锁定一类。
3. "有的干有的稀""有的A有的B"通常指**同一种东西的不同品种差异**，这是重要线索。
4. 先想"什么东西最常出现在这个场景"，再验证细节是否吻合，不要被单一特征带偏。
5. **先判断用户到底想找什么类型的东西**（店名？菜名？人名？歌名？书名？地方名？），
   候选必须全部是这一类型。用户说"想不起店名"，就给餐厅，不要给它的招牌菜；
   说"想不起那部剧"，就给剧名，不要给主演。
   描述里出现的菜品、角色、歌曲只能作为**定位线索**，不能直接当作答案。

只输出 JSON，格式：
{"candidates":[{"name":"标准名","also_called":["别名"],"family":"细族名","confidence":0.0-1.0,"reason":"一句话依据"}],
 "category":"food|music|doc|media|object|person|symptom|general",
 "features":["从描述中提取的3-5个最有区分力的特征词，每个2-6字，用于检索验证"],
 "clarify":{"question":"一个只用感官或场景描述、不含任何候选名的二选一问题","options":["感官描述A","感官描述B"]}}

关于 family（细族名）：填该事物所属的细分族类，如「柑橘」「薯类」「浆果」「根茎」「坚果」
「糕点」「民谣」「摇滚」「合同」「工具」等。同一族内的东西互为近亲（砂糖橘和椪柑同属「柑橘」），
不同族之间差异明显（「柑橘」和「薯类」是两族）。这个字段用于保证追问时能跨族对照。

关于 clarify：问题和选项都**只能用感官特征或使用场景来描述**，严禁出现任何候选名。
错误示例：「是柑橘还是地瓜？」「更接近橘子还是红薯？」
正确示例：「剥开后里面是一瓣一瓣的，还是一整块软瓤？」「吃的时候会流出汁水，还是会粘手的糖稀？」

用户描述：%s"""

# 品类相关的检索词、区块标签与语义统一由 core/schemas.py 提供


_ZHIDA_GATE = asyncio.Semaphore(1)
# 直答为日配额制（默认 100 次/天），接近上限时返回 HTTP 429。
# 这里串行化并做有限退避：重试太多只会更快耗尽当日配额。
_ZHIDA_RETRY = (2.0, 5.0)
_ZHIDA_MIN_GAP = 0.8        # 两次直答之间的最小间隔
_zhida_last = 0.0


async def _zhida_guarded(ctx: "Ctx", prompt: str, model: str, label: str) -> str | None:
    """直答调用：串行 + 限流退避。

    直答的限流表现为 HTTP 429（不是业务码 30001），且并发两个请求即触发。
    这里单独用一把信号量串行化，并对 429 做退避重试。
    """
    global _zhida_last
    for attempt in range(len(_ZHIDA_RETRY) + 1):
        async with _ZHIDA_GATE:
            gap = time.monotonic() - _zhida_last
            if gap < _ZHIDA_MIN_GAP:
                await asyncio.sleep(_ZHIDA_MIN_GAP - gap)
            ctx.api_calls += 1
            try:
                result = await zhida(prompt, model=model)
                _zhida_last = time.monotonic()
                return result
            except ZhihuError as exc:
                _zhida_last = time.monotonic()
                is_rate = exc.http_status == 429 or exc.code == 30001
                if is_rate and attempt < len(_ZHIDA_RETRY):
                    delay = _ZHIDA_RETRY[attempt]
                else:
                    ctx.warn(f"{label} 失败：{exc}")
                    return None
        await asyncio.sleep(delay)
    return None


async def s1_candidates(ctx: Ctx, query: str) -> dict[str, Any]:
    """直答 fast 产出候选 JSON。失败则返回空候选，由上层降级。"""
    reply = await _zhida_guarded(ctx, _CANDIDATE_PROMPT % query,
                                 MODEL_FAST, "候选生成")
    if reply is None:
        return {"candidates": [], "category": "", "features": [], "clarify": None}
    try:
        parsed = parse_json_reply(reply)
    except ZhihuError as exc:
        ctx.warn(f"候选解析失败：{exc}")
        return {"candidates": [], "category": "", "features": [], "clarify": None}

    raw = parsed.get("candidates")
    cands: list[dict[str, Any]] = []
    if isinstance(raw, list):
        for c in raw[:MAX_CANDIDATES]:
            if not isinstance(c, dict):
                continue
            name = str(c.get("name") or "").strip()
            if not name:
                continue
            try:
                conf = float(c.get("confidence") or 0.0)
            except (TypeError, ValueError):
                conf = 0.0
            also = c.get("also_called")
            cands.append({
                "name": name,
                "also_called": [str(a).strip() for a in also
                                if isinstance(a, (str, int))] if isinstance(also, list) else [],
                "family": str(c.get("family") or "").strip(),
                "confidence": max(0.0, min(conf, 1.0)),
                "reason": str(c.get("reason") or "").strip(),
            })

    clarify = parsed.get("clarify")
    if isinstance(clarify, dict):
        opts = clarify.get("options")
        clarify = {
            "question": str(clarify.get("question") or "").strip(),
            "options": [str(o).strip() for o in opts][:2] if isinstance(opts, list) else [],
        }
        if not clarify["question"] or len(clarify["options"]) < 2:
            clarify = None
    else:
        clarify = None

    return {
        "candidates": cands,
        "category": schemas.normalize(parsed.get("category")),
        "features": [str(f).strip() for f in parsed.get("features") or []
                     if isinstance(f, (str, int))][:5],
        "clarify": clarify,
    }


# ---------------------------------------------------------------- S2 证据检索

async def s2_evidence(ctx: Ctx, cands: list[dict[str, Any]],
                      category: str,
                      features: list[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """每个候选并发搜一次知乎，拿命中数、最高赞与特征命中情况。

    检索词里带上用户描述的特征（如"干瓤 稀瓤"），这样 S3 才能判断
    这些特征是否真的出现在该候选的讨论里，而不是只看热度。
    """
    hint = schemas.search_hint(category)
    feat_q = " ".join((features or [])[:3])
    tasks = [
        _safe_zhihu_search(ctx, f"{c['name']} {feat_q} {hint}".strip(),
                           count=MAX_EVIDENCE_PER_CANDIDATE,
                           label=f"候选 {c['name']}")
        for c in cands
    ]
    results = await asyncio.gather(*tasks) if tasks else []
    return {c["name"]: r for c, r in zip(cands, results)}


# ---------------------------------------------------------------- S2b 社区直检

_EXTRACT_PROMPT = """下面是用户的模糊描述，以及直接拿这段描述去知乎搜索得到的真实结果。
请判断：这些真实讨论里，反复出现的那个东西叫什么？

只看片段里**实际出现过**的名词，不要用你自己的联想补充。
如果片段里没有任何一个东西被反复提到，返回空数组。

用户描述：%(query)s

知乎真实搜索结果：
%(snippets)s

只输出 JSON，items 最多 2 个，按片段中出现频次从高到低：
{"items":[{"name":"实体名","family":"细族名，如柑橘/薯类/浆果/糕点/工具"}]}"""


async def s2b_from_community(ctx: Ctx, query: str) -> list[dict[str, str]]:
    """用用户原话直接搜知乎，从真实结果里反向抽取实体名与细族名。

    S1 的候选来自模型联想，单次调用结果不稳定（实测同一描述三次给出三组
    不同候选）。这一步绕开模型先验，直接看"社区里真实讨论的是什么"，
    把结果并入候选池，由 S3 用同一套证据标准裁决。

    返回 [{"name": ..., "family": ...}]，family 供追问做跨族对照。
    """
    items = await _safe_zhihu_search(ctx, query, count=MAX_EVIDENCE_PER_CANDIDATE,
                                     sort_by=None, label="原话直检")
    if not items:
        return []

    snippets = "\n".join(
        f"- {it['Title'][:40]} | {it['ContentText'][:150]}"
        for it in items if it.get("ContentText")
    )
    if not snippets:
        return []

    reply = await _zhida_guarded(
        ctx, _EXTRACT_PROMPT % {"query": query, "snippets": snippets},
        MODEL_FAST, "社区直检抽取")
    if reply is None:
        return []
    try:
        parsed = parse_json_reply(reply)
    except ZhihuError as exc:
        ctx.warn(f"社区直检解析失败：{exc}")
        return []

    raw = parsed.get("items")
    if not isinstance(raw, list):
        # 兼容旧格式 {"names": [...]}
        names = parsed.get("names")
        if isinstance(names, list):
            return [{"name": str(n).strip(), "family": ""}
                    for n in names[:2] if str(n).strip()]
        return []

    out: list[dict[str, str]] = []
    for it in raw[:2]:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        if name:
            out.append({"name": name, "family": str(it.get("family") or "").strip()})
    return out


# ---------------------------------------------------------------- S3 重排

def _feature_hit(items: list[dict[str, Any]], features: list[str]) -> float:
    """特征吻合度：用户描述的特征词在检索正文/评论里出现的比例。

    这是本项目的核心判据——高赞只代表话题热，命中特征才代表"说的就是它"。
    """
    if not features or not items:
        return 0.0
    blob = " ".join(
        (it.get("Title", "") + " " + it.get("ContentText", "") + " "
         + " ".join(it.get("Comments") or []))
        for it in items
    )
    hit = sum(1 for f in features if f and f in blob)
    return hit / len(features)


def s3_rerank(cands: list[dict[str, Any]],
              evidence: dict[str, list[dict[str, Any]]],
              features: list[str] | None = None) -> list[dict[str, Any]]:
    """重排。

    final = 0.35 * 模型 confidence
          + 0.25 * 归一化(该候选命中的最高 VoteUpCount)
          + 0.40 * 特征吻合度

    特征吻合度权重最高：用户描述里的"黄瓤""流糖稀"这类具体特征，
    比模型联想和话题热度更能决定"说的到底是不是它"。

    相比"模型 0.6 + 热度 0.4"的初版，这里把用户描述的特征词是否真的出现在
    知乎原文里单列为一项。否则高赞但不相关的候选会压过低赞但精确命中的候选。

    若某候选的检索被限流打成 0 条，其证据分并非"真的没人讨论"而是"没查到"，
    此时按模型置信度单独计分，避免排序被失败的请求带偏。
    """
    features = features or []
    tops: dict[str, int] = {}
    feats: dict[str, float] = {}
    for c in cands:
        items = evidence.get(c["name"]) or []
        tops[c["name"]] = max((i["VoteUpCount"] for i in items), default=0)
        feats[c["name"]] = _feature_hit(items, features)

    max_vote = max(tops.values(), default=0)
    ranked: list[dict[str, Any]] = []
    for c in cands:
        items = evidence.get(c["name"]) or []
        top_vote = tops[c["name"]]
        feat = feats[c["name"]]
        if items:
            norm = (top_vote / max_vote) if max_vote > 0 else 0.0
            final = 0.35 * c["confidence"] + 0.25 * norm + 0.40 * feat
        else:
            # 无证据可用：只保留模型意见，不额外惩罚
            final = 0.4 * c["confidence"]

        best = max(items, key=lambda i: i["VoteUpCount"], default=None)
        ranked.append({
            "name": c["name"],
            "also_called": c["also_called"],
            "family": c.get("family", ""),
            "confidence": round(final, 4),
            "model_confidence": round(c["confidence"], 4),
            "feature_hit": round(feat, 4),
            "hits": len(items),
            "top_vote": top_vote,
            "top_url": best["Url"] if best else "",
            "sample": (best["ContentText"][:MAX_SNIPPET] if best else ""),
            "author": best["AuthorName"] if best else "",
            "reason": c["reason"],
        })

    ranked.sort(key=lambda x: x["confidence"], reverse=True)
    return ranked


# ---------------------------------------------------------------- S5 深度取证

async def s5_deep(ctx: Ctx, entity: str,
                  base: list[dict[str, Any]] | None = None,
                  category: str | None = None
                  ) -> dict[str, list[dict[str, Any]]]:
    """并发 3 个知乎搜索 + 1 个全网搜索，debates 复用 S2 结果。

    检索词按品类取自 core/schemas.py：对一首歌不会再发「品种 区别」
    「怎么挑怎么选」这类无意义查询，而是问「翻唱 原唱 版本」「创作背景」。

    debates 原本要单独搜一次，但 S2 为该候选检索到的高赞讨论本身就是
    争议素材来源，复用它可以砍掉一次请求。
    """
    probes = schemas.probes(category, entity)
    tasks: list[Any] = [
        _safe_zhihu_search(ctx, q, count=MAX_EVIDENCE_PER_CANDIDATE, label=key)
        for key, q in probes
    ]
    tasks.append(_safe_global_search(ctx, schemas.crosslang_probe(category, entity),
                                     count=5, label="crosslang"))
    results = await asyncio.gather(*tasks)

    out = {key: results[i] for i, (key, _) in enumerate(probes)}
    out["crosslang"] = results[-1]
    # 争议：复用 S2 已取回的候选证据，不额外请求
    out["debates"] = list(base or [])[:MAX_EVIDENCE_PER_CANDIDATE]
    return out


# ---------------------------------------------------------------- S6 成卡

_CARD_PROMPT = """你是资料整理员。下面是从知乎和公开网页检索到的原文片段。
请把它们归纳成一张结构化知识卡。

铁律（最重要）：
- 只能使用下面片段里**已经出现过**的事实。禁止补充任何片段之外的实体名、数字、别名。
- 如果某个区块在片段里找不到依据，就返回空数组，不要编。
- 不要编造链接，from 字段一律填片段编号（如 "S3"），我会自己换成真实 URL。

命名规范：
- name 填**事物本体名**，不要带烹饪方式、状态或做法前缀。
  例如应填"地瓜"而不是"烤地瓜"，填"橘子"而不是"烤橘子"。
- 被去掉的那个带前缀的说法（如"烤地瓜"）要放进 aliases。
- 各地叫法、别名、外语名也放进 aliases。

本次整理的对象是【%(display)s】类，五个区块各自该填什么：
%(semantics)s

实体名：%(entity)s

原文片段：
%(snippets)s

只输出 JSON，不要解释：
{
 "name": "事物本体的标准名（不含做法前缀）",
 "aliases": ["别名、各地叫法、带做法前缀的说法"],
 "regions":   [{"region":"条目名","word":"说明","from":"片段编号"}],
 "varieties": [{"name":"条目名","trait":"特点","best_for":"适合什么场合或用途","from":"片段编号"}],
 "insider":   [{"text":"一句话要点","from":"片段编号"}],
 "debates":   [{"title":"争论点","stance_a":"一方","stance_b":"另一方","from":"片段编号"}],
 "crosslang": [{"lang":"en","term":"外语说法","note":"差异说明","from":"片段编号"}]
}"""

# 做法/状态前缀：卡名里要剥掉，剥掉后的原形式进 aliases
_COOK_PREFIXES = ("烤", "烘", "煮", "蒸", "炸", "冻", "炒", "焖", "卤", "腌")


def _strip_cooking(name: str) -> tuple[str, str]:
    """剥离做法前缀，返回 (本体名, 原名)。无前缀或剥完过短则不剥。"""
    raw = (name or "").strip()
    for p in _COOK_PREFIXES:
        if raw.startswith(p) and len(raw) - len(p) >= 2:
            return raw[len(p):].strip(), raw
    return raw, raw


def _build_snippets(deep: dict[str, list[dict[str, Any]]],
                    base: list[dict[str, Any]]) -> tuple[str, dict[str, dict[str, Any]]]:
    """把检索结果编号成 S1/S2/...，同时建立编号 -> 来源 的映射。"""
    lines: list[str] = []
    index: dict[str, dict[str, Any]] = {}
    seen_urls: set[str] = set()
    n = 0

    def add(item: dict[str, Any], tag: str) -> None:
        nonlocal n
        text = item.get("ContentText") or ""
        if not text:
            return
        # debates 复用 base 的结果，这里按 URL 去重，避免同一篇占两份 prompt 预算
        url = item.get("Url", "")
        if url and url in seen_urls:
            return
        if url:
            seen_urls.add(url)
        n += 1
        sid = f"S{n}"
        index[sid] = {
            "title": item.get("Title", ""),
            "url": item.get("Url", ""),
            "vote": item.get("VoteUpCount", 0),
            "author": item.get("AuthorName", ""),
        }
        body = text[:CARD_SNIPPET]
        comments = item.get("Comments") or []
        if comments:
            body += "  [评论] " + " / ".join(c[:45] for c in comments[:1])
        lines.append(f"[{sid}|{tag}] {item.get('Title', '')[:40]} "
                     f"(赞{item.get('VoteUpCount', 0)}) {body}")

    # debates 复用的就是 base，先按 debates 标签编号，base 再补充剩余部分
    for item in (deep.get("debates") or [])[:3]:
        add(item, "debates")
    for item in base[:2]:
        add(item, "base")
    for key in ("regions", "varieties", "insider", "crosslang"):
        for item in (deep.get(key) or [])[:3]:
            add(item, key)

    return "\n".join(lines), index


def _resolve(entries: Any, index: dict[str, dict[str, Any]],
             fields: tuple[str, ...]) -> list[dict[str, Any]]:
    """把模型返回的 from=片段编号 换成真实 URL；编号无效则 URL 留空。"""
    out: list[dict[str, Any]] = []
    if not isinstance(entries, list):
        return out
    for e in entries[:6]:
        if not isinstance(e, dict):
            continue
        src = index.get(str(e.get("from") or "").strip().upper())
        row: dict[str, Any] = {f: str(e.get(f) or "").strip() for f in fields}
        if not any(row.values()):
            continue
        row["url"] = src["url"] if src else ""
        if "author" in fields:
            row["author"] = row.get("author") or (src["author"] if src else "")
        out.append(row)
    return out


async def s6_card(ctx: Ctx, entity: str, deep: dict[str, list[dict[str, Any]]],
                  base: list[dict[str, Any]],
                  category: str | None = None
                  ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    snippets, index = _build_snippets(deep, base)
    cat = schemas.normalize(category)

    sources = [
        {"title": v["title"], "url": v["url"], "vote": v["vote"], "author": v["author"]}
        for v in index.values() if v["url"]
    ]
    sources.sort(key=lambda s: s["vote"], reverse=True)

    empty_card = {
        "name": entity, "aliases": [], "regions": [], "varieties": [],
        "insider": [], "debates": [], "crosslang": [], "sources": sources,
        "category": cat, "block_labels": schemas.block_labels(cat),
    }
    if not snippets:
        ctx.warn("深度取证未拿到任何原文片段，卡片降级为空")
        return empty_card, sources

    # 成卡用 fast：thinking 单次 20-40s 是冷启动耗时的主要来源，
    # 且本步只做"按片段归纳"，不需要深度推理。
    # 这是最终产出，限流导致空卡的代价最大，因此额外再给一轮完整重试。
    parsed: dict[str, Any] | None = None
    for round_no in range(2):
        reply = await _zhida_guarded(
            ctx,
            _CARD_PROMPT % {"entity": entity, "snippets": snippets,
                            "display": schemas.get(cat)["display"],
                            "semantics": schemas.semantics_text(cat)},
            MODEL_FAST, "卡片归纳")
        if reply is None:
            if round_no == 0:
                await asyncio.sleep(2.0)
                continue
            break
        try:
            parsed = parse_json_reply(reply)
            break
        except ZhihuError as exc:
            if round_no == 0:
                continue
            ctx.warn(f"卡片解析失败：{exc}")
    if parsed is None:
        return empty_card, sources

    aliases = parsed.get("aliases")
    alias_list = [str(a).strip() for a in aliases][:8] if isinstance(aliases, list) else []

    # 命名确定性后处理：
    #   S6 的 name 由模型自选，实测会从别名里挑另一个写法（例如 S3 确认
    #   的是「地瓜」，S6 却输出「番薯」），导致卡片标题与候选 top1 不一致。
    #   这里以 S3 确认的实体名为准强制覆盖，S6 原输出并入 aliases 去重，
    #   保证「用户点的那个候选」和「卡片标题」永远是同一个词。
    s6_name = str(parsed.get("name") or "").strip()
    entity_base, entity_original = _strip_cooking(entity)
    base_name = entity_base or entity

    # S6 原 name、带做法前缀的原说法，统一进 aliases（保序去重）
    for extra in (s6_name, entity_original):
        if extra and extra != base_name and extra not in alias_list:
            alias_list.insert(0, extra)
    # 剥离做法前缀后的 S6 名也补进去（如 S6 给「烤番薯」→「番薯」）
    if s6_name:
        s6_base, _ = _strip_cooking(s6_name)
        if s6_base and s6_base != base_name and s6_base not in alias_list:
            alias_list.insert(0, s6_base)

    card = {
        "name": base_name,
        "aliases": alias_list[:8],
        "regions": _resolve(parsed.get("regions"), index, ("region", "word")),
        "varieties": _resolve(parsed.get("varieties"), index, ("name", "trait", "best_for")),
        "insider": _resolve(parsed.get("insider"), index, ("text", "author")),
        "debates": _resolve(parsed.get("debates"), index, ("title", "stance_a", "stance_b")),
        "crosslang": _resolve(parsed.get("crosslang"), index, ("lang", "term", "note")),
        "sources": sources,
        "category": cat,
        "block_labels": schemas.block_labels(cat),
    }
    # insider 需要 vote 字段（见第 5 节契约）
    for row in card["insider"]:
        match = next((s for s in sources if s["url"] == row["url"]), None)
        row["vote"] = match["vote"] if match else 0
    return card, sources


# ---------------------------------------------------------------- 编排入口

def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _empty_card(name: str = "", category: str | None = None) -> dict[str, Any]:
    cat = schemas.normalize(category)
    return {"name": name, "aliases": [], "regions": [], "varieties": [],
            "insider": [], "debates": [], "crosslang": [], "sources": [],
            "category": cat, "block_labels": schemas.block_labels(cat)}


_FAMILY_FALLBACK = (
    ("薯", "薯类"), ("瓜", "瓜类"), ("橘", "柑橘"), ("柑", "柑橘"), ("桔", "柑橘"),
    ("橙", "柑橘"), ("柚", "柑橘"), ("梨", "梨类"), ("栗", "坚果"), ("枣", "干果"),
    ("枣", "干果"), ("糕", "糕点"), ("饼", "糕点"),
)


def _family_of(c: dict[str, Any]) -> str:
    """取候选的细族名。模型没给时按名称关键字兜底，再不行用名称本身。"""
    fam = str(c.get("family") or "").strip()
    if fam:
        return fam
    name = c.get("name", "")
    for kw, f in _FAMILY_FALLBACK:
        if kw in name:
            return f
    return name


def _contains_answer_word(text: str, ranked: list[dict[str, Any]]) -> bool:
    """选项文案里是否出现了候选名或其别名（直接给答案，不允许）。"""
    for c in ranked:
        for word in [c.get("name", ""), *(c.get("also_called") or [])]:
            w = str(word).strip()
            if len(w) >= 2 and w in text:
                return True
    return False


def _pick_cross_family(ranked: list[dict[str, Any]]) -> tuple[dict, dict] | None:
    """挑一对**不同族**的候选用于对照。

    若 top1 与 top2 同族（如砂糖橘 vs 椪柑都属柑橘），则在其余候选中
    找第一个异族者，取该族中证据最强的那个来跟 top1 对照。
    """
    if len(ranked) < 2:
        return None
    top1 = ranked[0]
    f1 = _family_of(top1)
    for c in ranked[1:]:
        if _family_of(c) != f1:
            return top1, c
    return None


_CLARIFY_REGEN = """用户在找一个想不起名字的东西，描述是：%(query)s

系统现在无法在两类东西之间定夺：
  A 类：%(fam_a)s
  B 类：%(fam_b)s

请出一个二选一问题，帮用户区分这两类。

铁律：
- 问题和两个选项都**只能用感官特征或使用场景**来描述（外观、口感、吃法、声音、使用方式、出现场合）。
- **严禁出现任何具体名称**，包括这两类的族名和任何具体品名。
- 选项要让普通人凭记忆就能选，不需要专业知识。

错误示例：「是柑橘还是薯类？」「更接近橘子还是红薯？」
正确示例：{"question":"剥开之后，里面是一瓣一瓣分开的，还是一整块实心的？","options":["一瓣一瓣分开","一整块实心"]}

只输出 JSON：{"question":"...","options":["...","..."]}"""


async def _build_clarify(ctx: Ctx, query: str, model_clarify: Any,
                         ranked: list[dict[str, Any]]) -> dict[str, Any]:
    """生成追问：跨族对照 + 选项不含答案词。

    流程：
      1. 先用 S1 自带的 clarify，但必须通过"不含候选名"校验；
      2. 不通过则按 family 挑一对异族候选，让模型按感官维度重出一题（1 次）；
      3. 仍不通过则退回"族级对照"——直接用两个族名作为选项。

    这样保证两个选项分属不同族，用户不会被困在同一族内部（如只能在
    砂糖橘和椪柑之间选，而正确答案地瓜根本不在选项里）。
    """
    # 1) 模型自带的 clarify
    if isinstance(model_clarify, dict):
        q = str(model_clarify.get("question") or "").strip()
        opts = [str(o).strip() for o in (model_clarify.get("options") or [])
                if str(o).strip()]
        if q and len(opts) >= 2:
            blob = q + " " + " ".join(opts)
            if not _contains_answer_word(blob, ranked):
                return {"question": q, "options": opts[:2], "source": "model"}

    # 2) 跨族重生成一次
    pair = _pick_cross_family(ranked)
    if pair:
        fam_a, fam_b = _family_of(pair[0]), _family_of(pair[1])
        reply = await _zhida_guarded(
            ctx, _CLARIFY_REGEN % {"query": query, "fam_a": fam_a, "fam_b": fam_b},
            MODEL_FAST, "追问重生成")
        if reply:
            try:
                p2 = parse_json_reply(reply)
                q2 = str(p2.get("question") or "").strip()
                o2 = [str(o).strip() for o in (p2.get("options") or []) if str(o).strip()]
                if q2 and len(o2) >= 2 and not _contains_answer_word(q2 + " " + " ".join(o2), ranked):
                    return {"question": q2, "options": o2[:2],
                            "source": "cross_family",
                            "families": [fam_a, fam_b]}
            except ZhihuError:
                pass

        # 3) 退回族级对照
        ctx.warn("追问选项重生成未通过校验，退回族级对照")
        return {"question": "你印象里它属于下面哪一类？",
                "options": [fam_a, fam_b],
                "source": "family_fallback",
                "families": [fam_a, fam_b]}

    return {"question": "", "options": [], "source": "none"}


def _canon(name: str) -> str:
    """候选归一化键：剥做法前缀、去括号补注、去标点，用于同义候选合并。"""
    raw = (name or "").strip()
    for ch in "（(":
        if ch in raw:
            raw = raw.split(ch)[0].strip()
    base, _ = _strip_cooking(raw)
    return base.replace(" ", "").replace("/", "").replace("、", "")


# 同义词归并表：同一事物的不同叫法合并到同一候选，避免票被劈散
_SYNONYM_GROUPS = (
    ("地瓜", "红薯", "蜜薯", "白薯", "甘薯", "番薯", "红苕", "山芋", "烘山芋"),
)


def _synonym_key(canon: str) -> str:
    for group in _SYNONYM_GROUPS:
        if canon in group:
            return group[0]
    return canon


def _merge_candidates(cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """合并同义候选。

    实测"烤红薯（烤地瓜/烤蜜薯）""烤红薯""烤地瓜"会作为三个候选并存，
    把同一事物的置信度劈成三份，导致 top1 永远过不了确认阈值。
    这里按归一化键合并，置信度取组内最大值，别名互相补全。
    """
    merged: dict[str, dict[str, Any]] = {}
    for c in cands:
        key = _synonym_key(_canon(c["name"]))
        if not key:
            continue
        if key not in merged:
            merged[key] = {**c, "name": key}
            continue
        cur = merged[key]
        cur["confidence"] = max(cur["confidence"], c["confidence"])
        if not cur.get("family") and c.get("family"):
            cur["family"] = c["family"]
        for alias in [c["name"], *c.get("also_called", [])]:
            if alias and alias != key and alias not in cur["also_called"]:
                cur["also_called"].append(alias)
        if not cur.get("reason"):
            cur["reason"] = c.get("reason", "")
    out = list(merged.values())
    out.sort(key=lambda x: x["confidence"], reverse=True)
    return out[:MAX_CANDIDATES]


async def ask(query: str, lang: str = "zh", *,
              chosen: str | None = None,
              use_cache: bool = True,
              ctx_text: str = "",
              avoid: str = "") -> dict[str, Any]:
    """完整编排。chosen 非空表示用户已确认，跳过追问直接出卡。"""
    query = (query or "").strip()
    if not query:
        raise ValueError("query 不能为空")

    suffix = f"chosen={chosen}" if chosen else ""
    if use_cache:
        hit = cache.get(query, lang, suffix)
        if hit:
            hit.setdefault("meta", {})["cached"] = True
            return hit

    started = time.perf_counter()
    ctx = Ctx()

    # 用户确认的信息并入检索语境：无论 chosen 是实体名还是属性词，
    # 都让 S1/S2b 在这个新约束下重新给候选，而不是沿用上一轮跑偏的候选池。
    search_text = f"{query} {chosen.strip()}" if chosen else query

    # S1 + S2b 并发：模型联想与社区直检互不依赖，串行会白等一轮网络往返。
    # S2b 用原话搜知乎，把真实讨论里的实体并入候选池，
    # 让"社区说是什么"和"模型猜是什么"在同一套证据标准下竞争。
    # 两步都要调直答，而直答并发即 429，已由 _ZHIDA_GATE 串行化；
    # 这里顺序执行，避免无谓的退避等待。S2b 内部的知乎搜索仍是并发的。
    s1 = await s1_candidates(ctx, search_text)
    community = await s2b_from_community(ctx, search_text)
    cands = s1["candidates"]
    features = s1.get("features") or []
    known = {c["name"] for c in cands}
    for item in community:
        name = item.get("name", "")
        if name and name not in known:
            cands.append({
                "name": name, "also_called": [],
                "family": item.get("family", ""),
                "confidence": 0.5,  # 中性先验，胜负交给 S3 的证据分
                "reason": "来自知乎社区对该描述的真实讨论",
            })
            known.add(name)

    if avoid:
        _av = {x.strip() for x in avoid.replace("，", ",").split(",") if x.strip()}
        _kept = [c for c in cands if c.get("name") not in _av]
        if _kept:          # 全被排掉就保留原结果，别让「换一换」变成空
            cands = _kept
    cands = _merge_candidates(cands)

    if not cands and not chosen:
        return {
            "query": query, "lang": lang, "candidates": [], "clarify": None,
            "card": _empty_card(),
            "meta": {"api_calls": ctx.api_calls, "cached": False,
                     "warnings": ctx.warnings or ["未能生成候选"],
                     "elapsed_sec": round(time.perf_counter() - started, 2),
                     "generated_at": _now()},
        }

    # S2 + S3
    evidence = await s2_evidence(ctx, cands, s1["category"], features)
    ranked = s3_rerank(cands, evidence, features)

    # S4 追问判定
    if chosen:
        picked = chosen.strip()
        # chosen 可能是实体名（"地瓜"），也可能是追问给出的属性选项
        # （"整颗带皮烤"）。属性选项不是实体，不能直接当答案，
        # 此时取排序后的 top1 作为实体——此轮检索已把该属性并入查询。
        match = next((c for c in ranked if c["name"] == picked), None)
        if match:
            entity = picked
            ranked.sort(key=lambda x: (x["name"] != entity, -x["confidence"]))
        else:
            entity = ranked[0]["name"] if ranked else picked
    else:
        top1 = ranked[0] if ranked else None
        top2 = ranked[1] if len(ranked) > 1 else None
        # 追问条件：绝对分不足 **且** 没有拉开明显差距。
        # 若 top1 大幅领先（如 0.57 对 0.30），说明证据已指向唯一答案，
        # 此时再追问只会徒增一步，对用户是噪声。
        #
        # 另一条放行通道：特征吻合度压倒性领先。S1 每次给的候选集不稳定，
        # 综合分会在阈值附近抖动；但"用户描述的特征到底在谁的讨论里出现过"
        # 是客观的，它单独领先一截时就足以定案。
        lead = top1["confidence"] - top2["confidence"] if (top1 and top2) else 1.0
        feat_lead = (top1.get("feature_hit", 0) - top2.get("feature_hit", 0)
                     if (top1 and top2) else 1.0)
        feature_decisive = bool(top1 and top1.get("feature_hit", 0) >= 0.4
                                and feat_lead >= 0.2)
        if (top1 and top1["confidence"] < CONFIRM_THRESHOLD
                and lead < CONFIRM_MARGIN and not feature_decisive and top2):
            clarify = await _build_clarify(ctx, query, s1.get("clarify"), ranked)
            return {
                "query": query, "lang": lang, "candidates": ranked,
                "clarify": clarify, "card": _empty_card("", s1["category"]),
                "meta": {"api_calls": ctx.api_calls, "cached": False,
                         "warnings": ctx.warnings, "need_clarify": True,
                         "elapsed_sec": round(time.perf_counter() - started, 2),
                         "generated_at": _now()},
            }
        entity = top1["name"] if top1 else ""

    # S5 + S6
    base = evidence.get(entity) or []
    category = s1["category"]
    deep = await s5_deep(ctx, entity, base, category)
    card, _ = await s6_card(ctx, entity, deep, base, category)

    result = {
        "query": query, "lang": lang, "candidates": ranked,
        "clarify": None, "card": card,
        "meta": {"api_calls": ctx.api_calls, "cached": False,
                 "warnings": ctx.warnings,
                 "elapsed_sec": round(time.perf_counter() - started, 2),
                 "generated_at": _now()},
    }
    if use_cache:
        cache.set(query, result, lang, suffix)
    return result


# 关系型追问：这类问题要的是"结合上文说一句话"，不是又出一张实体卡
_REL_RE = re.compile(
    r"多远|距离|怎么去|附近|哪个近|哪家近|谁更|哪个更|差多少|隔多远|离.{0,8}远")


async def ask_stream(query: str, lang: str = "zh", *,
                     chosen: str | None = None,
                     use_cache: bool = True,
                     ctx_text: str = "",
                     avoid: str = ""):
    """与 ask() 同一套编排，但分段产出事件，供前端渐进渲染。

    事件序列：
      stage     阶段播报（含进度文案）
      candidates 候选就绪 —— 前端此时即可渲染第 2 屏，不必等整卡
      clarify   需要追问 —— 终止事件
      card      知识卡就绪 —— 终止事件
      error     失败 —— 终止事件

    ask() 保持原样不变，两者共用下层 S1-S6 函数。
    """
    query = (query or "").strip()
    if not query:
        yield {"type": "error", "message": "query 不能为空"}
        return

    suffix = f"chosen={chosen}" if chosen else ""
    if use_cache:
        hit = cache.get(query, lang, suffix)
        if hit:
            hit.setdefault("meta", {})["cached"] = True
            if hit.get("candidates"):
                yield {"type": "candidates", "candidates": hit["candidates"]}
            if hit.get("clarify"):
                yield {"type": "clarify", "clarify": hit["clarify"],
                       "candidates": hit.get("candidates", []), "meta": hit["meta"]}
            else:
                yield {"type": "card", "result": hit}
            return

    started = time.perf_counter()
    ctx = Ctx()

    # 追问关系型问题（"上一个那家离这个多远""哪个更近"）不适合套六区块卡片，
    # 直接让直答结合上文给一段话，前端渲染成对话气泡。
    if ctx_text and _REL_RE.search(query):
        yield {"type": "stage", "step": "s1", "text": "正在结合上文回答"}
        reply = await _zhida_guarded(
            ctx,
            "上文对话已确认的信息：" + ctx_text
            + "\n\n用户接着问：" + query
            + "\n\n要求：只基于上文信息和常识回答，不超过 120 字，"
              "不确定就直说不知道，不要编造具体地址、距离或时间。",
            MODEL_FAST, "上文追问")
        if reply:
            yield {"type": "answer", "text": reply.strip(),
                   "meta": {"cached": False,
                            "elapsed_sec": round(time.perf_counter() - started, 2),
                            "api_calls": ctx.api_calls, "warnings": ctx.warnings}}
        else:
            yield {"type": "error", "message": "结合上文回答失败，请重试"}
        return

    # 上文并入检索语境：让 S1/S2b 知道"他刚才说的是谁"，从而解析代词引用。
    search_text = f"{query} {chosen.strip()}" if chosen else query
    if ctx_text:
        search_text += f"（上文已确认：{ctx_text}）"
    if avoid:
        # 用户点了「换一换」：明确排除已看过的，逼模型给真正的其他可能
        search_text += (f"（下面这些已经给他看过了，请给出**其他**可能，"
                        f"不要再重复：{avoid}）")

    yield {"type": "stage", "step": "s1", "text": "正在生成候选 · 同时检索知乎社区"}
    # 与 ask() 一致：S1 与 S2b 并发，省掉一轮串行等待
    # 两步都要调直答，而直答并发即 429，已由 _ZHIDA_GATE 串行化；
    # 这里顺序执行，避免无谓的退避等待。S2b 内部的知乎搜索仍是并发的。
    s1 = await s1_candidates(ctx, search_text)
    community = await s2b_from_community(ctx, search_text)
    cands = s1["candidates"]
    features = s1.get("features") or []

    known = {c["name"] for c in cands}
    for item in community:
        name = item.get("name", "")
        if name and name not in known and len(cands) < MAX_CANDIDATES:
            cands.append({"name": name, "also_called": [],
                          "family": item.get("family", ""),
                          "confidence": 0.5,
                          "reason": "来自知乎社区对该描述的真实讨论"})
            known.add(name)

    if avoid:
        _av = {x.strip() for x in avoid.replace("，", ",").split(",") if x.strip()}
        _kept = [c for c in cands if c.get("name") not in _av]
        if _kept:
            cands = _kept
    cands = _merge_candidates(cands)

    if not cands and not chosen:
        yield {"type": "error", "message": "未能生成候选"}
        return

    yield {"type": "stage", "step": "s2",
           "text": f"正在检索知乎 {len(cands)} 个候选", "total": len(cands)}
    evidence = await s2_evidence(ctx, cands, s1["category"], features)
    ranked = s3_rerank(cands, evidence, features)

    # 候选先出就渲染，不等整卡
    yield {"type": "candidates", "candidates": ranked}

    if chosen:
        picked = chosen.strip()
        # chosen 可能是实体名（"地瓜"），也可能是追问给出的属性选项
        # （"整颗带皮烤"）。属性选项不是实体，不能直接当答案，
        # 此时取排序后的 top1 作为实体——此轮检索已把该属性并入查询。
        match = next((c for c in ranked if c["name"] == picked), None)
        if match:
            entity = picked
            ranked.sort(key=lambda x: (x["name"] != entity, -x["confidence"]))
        else:
            entity = ranked[0]["name"] if ranked else picked
    else:
        top1 = ranked[0] if ranked else None
        top2 = ranked[1] if len(ranked) > 1 else None
        # 追问条件：绝对分不足 **且** 没有拉开明显差距。
        # 若 top1 大幅领先（如 0.57 对 0.30），说明证据已指向唯一答案，
        # 此时再追问只会徒增一步，对用户是噪声。
        #
        # 另一条放行通道：特征吻合度压倒性领先。S1 每次给的候选集不稳定，
        # 综合分会在阈值附近抖动；但"用户描述的特征到底在谁的讨论里出现过"
        # 是客观的，它单独领先一截时就足以定案。
        lead = top1["confidence"] - top2["confidence"] if (top1 and top2) else 1.0
        feat_lead = (top1.get("feature_hit", 0) - top2.get("feature_hit", 0)
                     if (top1 and top2) else 1.0)
        feature_decisive = bool(top1 and top1.get("feature_hit", 0) >= 0.4
                                and feat_lead >= 0.2)
        if (top1 and top1["confidence"] < CONFIRM_THRESHOLD
                and lead < CONFIRM_MARGIN and not feature_decisive and top2):
            clarify = await _build_clarify(ctx, query, s1.get("clarify"), ranked)
            meta = {"api_calls": ctx.api_calls, "cached": False,
                    "warnings": ctx.warnings, "need_clarify": True,
                    "elapsed_sec": round(time.perf_counter() - started, 2),
                    "generated_at": _now()}
            payload = {"query": query, "lang": lang, "candidates": ranked,
                       "clarify": clarify, "card": _empty_card("", s1["category"]), "meta": meta}
            if use_cache:
                cache.set(query, payload, lang, suffix)
            yield {"type": "clarify", "clarify": clarify,
                   "candidates": ranked, "meta": meta}
            return
        entity = top1["name"] if top1 else ""

    yield {"type": "stage", "step": "s5", "text": f"正在深挖「{entity}」的资料"}
    base = evidence.get(entity) or []
    category = s1["category"]
    deep = await s5_deep(ctx, entity, base, category)

    yield {"type": "stage", "step": "s6", "text": "正在整理知识卡"}
    card, _ = await s6_card(ctx, entity, deep, base, category)

    result = {
        "query": query, "lang": lang, "candidates": ranked,
        "clarify": None, "card": card,
        "meta": {"api_calls": ctx.api_calls, "cached": False,
                 "warnings": ctx.warnings,
                 "elapsed_sec": round(time.perf_counter() - started, 2),
                 "generated_at": _now()},
    }
    if use_cache:
        cache.set(query, result, lang, suffix)
    yield {"type": "card", "result": result}


if __name__ == "__main__":
    DEMO = "冬天东北街头卖的，橘色，皮坑坑洼洼不规整，烤着吃，有的干有的稀"

    async def _main() -> None:
        out = await ask(DEMO, use_cache=False)
        print(json.dumps(out, ensure_ascii=False, indent=2))

    asyncio.run(_main())
