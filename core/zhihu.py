"""知乎开放平台封装 —— 本项目唯一的 HTTP 出口。

硬性约束（见需求书第 1 节）：
  1. 任何 URL 只能取自接口返回的 Url 字段，本模块不拼接、不编造链接。
  2. Access Secret 仅从环境变量 ZHIHU_ACCESS_SECRET 读取，绝不打印、绝不落盘。
  3. 本模块只做"取数据"，不做归纳判断。

自测入口：python -m core.zhihu
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from typing import Any

import httpx

# ---------------------------------------------------------------- 常量

API_BASE = "https://developer.zhihu.com"

EP_ZHIHU_SEARCH = f"{API_BASE}/api/v1/content/zhihu_search"
EP_GLOBAL_SEARCH = f"{API_BASE}/api/v1/content/global_search"
EP_ZHIDA = f"{API_BASE}/v1/chat/completions"
EP_QUESTION_ANSWERS = f"{API_BASE}/api/v1/content/question_answers"
EP_HOT_LIST = f"{API_BASE}/api/v1/content/hot_list"

DEFAULT_TIMEOUT = 30.0
ZHIDA_TIMEOUT = 90.0

MODEL_FAST = "zhida-fast-1p5"
MODEL_THINKING = "zhida-thinking-1p5"


class ZhihuError(RuntimeError):
    """接口调用失败。code 为开放平台业务码，http_status 为 HTTP 状态码。"""

    def __init__(self, message: str, *, code: int | None = None,
                 http_status: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


# ---------------------------------------------------------------- 鉴权

def get_secret() -> str:
    """读取密钥。缺失时抛错，错误信息里不含任何密钥片段。"""
    secret = os.environ.get("ZHIHU_ACCESS_SECRET", "").strip()
    if not secret:
        raise ZhihuError(
            "环境变量 ZHIHU_ACCESS_SECRET 未设置。请先设置后再运行。"
        )
    return secret


def has_secret() -> bool:
    return bool(os.environ.get("ZHIHU_ACCESS_SECRET", "").strip())


def _headers(*, json_body: bool = False) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {get_secret()}",
        "X-Request-Timestamp": str(int(time.time())),
    }
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def _safe_detail(text: str, limit: int = 200) -> str:
    """截断响应正文用于报错；响应体不含密钥，但仍限制长度避免噪声。"""
    text = (text or "").replace("\n", " ").strip()
    return text[:limit]


# ---------------------------------------------------------------- 底层请求

async def _get(url: str, params: dict[str, Any],
               *, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """GET 请求，返回 Data 部分。"""
    clean = {k: v for k, v in params.items() if v is not None}
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url, params=clean, headers=_headers())
    return _unwrap(resp, url)


async def _post_json(url: str, body: dict[str, Any],
                     *, timeout: float = DEFAULT_TIMEOUT) -> dict[str, Any]:
    """POST JSON，返回原始 JSON（直答走 OpenAI 兼容格式，不含 Data 包装）。"""
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(url, json=body, headers=_headers(json_body=True))
    if resp.status_code != 200:
        raise ZhihuError(
            f"{url} HTTP {resp.status_code}: {_safe_detail(resp.text)}",
            http_status=resp.status_code,
        )
    try:
        return resp.json()
    except ValueError as exc:
        raise ZhihuError(f"{url} 返回非 JSON: {_safe_detail(resp.text)}") from exc


def _unwrap(resp: httpx.Response, url: str) -> dict[str, Any]:
    """校验 HTTP 状态与业务 Code，返回 Data。"""
    if resp.status_code != 200:
        raise ZhihuError(
            f"{url} HTTP {resp.status_code}: {_safe_detail(resp.text)}",
            http_status=resp.status_code,
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise ZhihuError(f"{url} 返回非 JSON: {_safe_detail(resp.text)}") from exc

    code = payload.get("Code")
    if code != 0:
        raise ZhihuError(
            f"{url} 业务错误 Code={code}: {payload.get('Message')}",
            code=code if isinstance(code, int) else None,
            http_status=resp.status_code,
        )
    data = payload.get("Data")
    return data if isinstance(data, dict) else {}


# ---------------------------------------------------------------- 字段清洗

def _s(value: Any) -> str:
    """取字符串；None 与非字符串统一成 ""（URL 取不到就留空，不编造）。"""
    return value.strip() if isinstance(value, str) else ""


def _i(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _norm_zhihu_item(raw: dict[str, Any]) -> dict[str, Any]:
    """知乎搜索条目 -> 统一结构。评论片段随搜索结果附带，不额外调接口。"""
    comments = raw.get("CommentInfoList")
    comment_texts: list[str] = []
    if isinstance(comments, list):
        for c in comments:
            if isinstance(c, dict):
                text = _s(c.get("Content"))
                if text:
                    comment_texts.append(text)

    return {
        "Title": _s(raw.get("Title")),
        "ContentText": _s(raw.get("ContentText")),
        "Url": _s(raw.get("Url")),
        "VoteUpCount": _i(raw.get("VoteUpCount")),
        "CommentCount": _i(raw.get("CommentCount")),
        "AuthorName": _s(raw.get("AuthorName")),
        "AuthorBadgeText": _s(raw.get("AuthorBadgeText")),
        "CreateTime": _i(raw.get("CreateTime")),
        "ContentType": _s(raw.get("ContentType")),
        "Comments": comment_texts,
    }


def _norm_global_item(raw: dict[str, Any]) -> dict[str, Any]:
    """全网搜索条目 -> 统一结构。

    实测全网搜索返回的字段结构与知乎搜索一致（ContentText / AuthorName 等），
    并非文档示例中的 Snippet / SiteName，因此此处按实际字段取值。
    """
    return {
        "Title": _s(raw.get("Title")),
        "ContentText": _s(raw.get("ContentText")),
        "Url": _s(raw.get("Url")),
        "AuthorName": _s(raw.get("AuthorName")),
        "VoteUpCount": _i(raw.get("VoteUpCount")),
        "ContentType": _s(raw.get("ContentType")),
        "EditTime": _i(raw.get("EditTime")),
        "AuthorityLevel": _s(raw.get("AuthorityLevel")),
    }


# ---------------------------------------------------------------- 1) 知乎搜索

SORT_VOTE_DESC = "VoteUpCount:desc"


async def zhihu_search(query: str, count: int = 10,
                       sort_by: str | None = None) -> list[dict[str, Any]]:
    """知乎站内搜索。参数名大写（Query/Count/SortBy）。

    SortBy 实测必须用冒号分隔："VoteUpCount:desc"。
    空格写法（"VoteUpCount desc"）会被服务端拒为 10001 invalid SortBy field。
    也支持带范围过滤，如 "CommentCount:none:(10,)"。

    count 上限为 10，超出由服务端截断；此处也做一次本地收敛。
    """
    query = (query or "").strip()
    if not query:
        raise ZhihuError("zhihu_search: Query 不能为空")

    params: dict[str, Any] = {
        "Query": query,
        "Count": max(1, min(int(count), 10)),
    }
    if sort_by:
        params["SortBy"] = sort_by

    data = await _get(EP_ZHIHU_SEARCH, params)
    items = data.get("Items")
    if not isinstance(items, list):
        return []
    return [_norm_zhihu_item(x) for x in items if isinstance(x, dict)]


# ---------------------------------------------------------------- 2) 全网搜索

async def global_search(query: str, count: int = 10,
                        search_db: str = "all",
                        filter_expr: str | None = None) -> list[dict[str, Any]]:
    """全网搜索。

    实测参数名为大写 Query/Count（与文档示例的小写 query/count 不同，
    小写会被拒为 10001 query is required）。search_db 大小写均被接受。
    """
    query = (query or "").strip()
    if not query:
        raise ZhihuError("global_search: Query 不能为空")

    params: dict[str, Any] = {
        "Query": query,
        "Count": max(1, min(int(count), 20)),
        "search_db": search_db,
    }
    if filter_expr:
        params["filter"] = filter_expr
    data = await _get(EP_GLOBAL_SEARCH, params)

    items = data.get("Items")
    if not isinstance(items, list):
        # 全网搜索返回结构可能带 WebResults，做一次兼容
        items = data.get("WebResults")
    if not isinstance(items, list):
        return []
    return [_norm_global_item(x) for x in items if isinstance(x, dict)]


# ---------------------------------------------------------------- 3) 直答

async def zhida(prompt: str, model: str = MODEL_FAST) -> str:
    """直答，返回 choices[0].message.content 纯文本。

    thinking 档位在长 prompt 下可能把输出预算耗在 reasoning_content 上而让
    content 为空；此时回落到 reasoning_content，由调用方再做 JSON 提取。
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ZhihuError("zhida: prompt 不能为空")

    body = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False,
    }
    payload = await _post_json(EP_ZHIDA, body, timeout=ZHIDA_TIMEOUT)

    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        raise ZhihuError(f"zhida: 响应缺少 choices: {_safe_detail(json.dumps(payload, ensure_ascii=False))}")
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(message, dict):
        raise ZhihuError("zhida: 响应缺少 message")

    content = message.get("content")
    if isinstance(content, str) and content.strip():
        return content.strip()

    fallback = message.get("reasoning_content")
    if isinstance(fallback, str) and fallback.strip():
        return fallback.strip()

    raise ZhihuError("zhida: 响应正文为空")


def parse_json_reply(text: str) -> dict[str, Any]:
    """从直答回复中提取 JSON。容忍 ```json 围栏与前后多余文字。"""
    raw = (text or "").strip()
    if raw.startswith("```"):
        lines = [ln for ln in raw.splitlines() if not ln.strip().startswith("```")]
        raw = "\n".join(lines).strip()

    try:
        parsed = json.loads(raw)
    except ValueError:
        start, end = raw.find("{"), raw.rfind("}")
        if start == -1 or end <= start:
            raise ZhihuError("无法从直答回复中解析出 JSON")
        try:
            parsed = json.loads(raw[start:end + 1])
        except ValueError as exc:
            raise ZhihuError("无法从直答回复中解析出 JSON") from exc

    if not isinstance(parsed, dict):
        raise ZhihuError("直答返回的 JSON 不是对象")
    return parsed


# ---------------------------------------------------------------- 4) 问题回答

async def question_answers(question_url: str, offset: int = 0,
                           limit: int = 20) -> dict[str, Any]:
    """取某问题下的回答摘要。返回 {"items": [...], "paging": {...}}。

    Summary 是服务端摘要或截取文本，不是回答全文，也不是 AI 摘要。
    """
    question_url = (question_url or "").strip()
    if not question_url:
        raise ZhihuError("question_answers: QuestionUrl 不能为空")

    params = {
        "QuestionUrl": question_url,
        "Offset": max(0, int(offset)),
        "Limit": max(1, min(int(limit), 50)),
    }
    data = await _get(EP_QUESTION_ANSWERS, params)

    raw_items = data.get("Items")
    items = []
    if isinstance(raw_items, list):
        for x in raw_items:
            if not isinstance(x, dict):
                continue
            items.append({
                "ContentType": _s(x.get("ContentType")),
                "ContentToken": _s(x.get("ContentToken")),
                "Url": _s(x.get("Url")),
                "Summary": _s(x.get("Summary")),
            })

    raw_paging = data.get("Paging")
    paging = raw_paging if isinstance(raw_paging, dict) else {}
    return {
        "items": items,
        "paging": {
            "IsEnd": bool(paging.get("IsEnd", True)),
            "NextOffset": paging.get("NextOffset"),
            "Totals": paging.get("Totals"),
        },
    }


# ---------------------------------------------------------------- 5) 热榜

async def hot_list(limit: int = 30) -> list[dict[str, Any]]:
    """知乎热榜。参数名小写 limit，范围 1-30。"""
    params = {"limit": max(1, min(int(limit), 30))}
    data = await _get(EP_HOT_LIST, params)

    items = data.get("Items")
    if not isinstance(items, list):
        return []
    out = []
    for x in items:
        if not isinstance(x, dict):
            continue
        out.append({
            "Title": _s(x.get("Title")),
            "Url": _s(x.get("Url")),
            "Summary": _s(x.get("Summary")) or _s(x.get("Excerpt")),
            "Thumbnail": _s(x.get("Thumbnail")) or _s(x.get("ThumbnailUrl")),
        })
    return out


# ---------------------------------------------------------------- 自测入口

_CANDIDATE_PROMPT = """用户在描述一个想不起来名字的东西。请给出 3-5 个候选，按可能性从高到低排序。
只输出 JSON，格式：
{"candidates":[{"name":"标准名","also_called":["别名"],"confidence":0.0-1.0,"reason":"一句话依据"}],
 "category":"food|song|file|memory|object",
 "clarify":{"question":"一个能区分前两名的二选一问题","options":["选项A","选项B"]}}

用户描述：%s"""

_DEMO_QUERY = "冬天东北街头卖的，橘色，皮坑坑洼洼，烤着吃，有的干有的稀"


def _is_zhihu_url(url: str) -> bool:
    return url.startswith("https://www.zhihu.com/") or url.startswith("https://zhuanlan.zhihu.com/")


async def _selftest() -> int:
    """逐个打通 5 个接口，打印地瓜相关结果。返回失败数。"""
    print("=" * 72)
    print("core.zhihu 自测 —— 五个接口逐个打通")
    print("=" * 72)
    print(f"密钥来源：环境变量 ZHIHU_ACCESS_SECRET（已设置：{has_secret()}）")
    print("（密钥本身不打印）\n")

    failures: list[str] = []
    urls_seen: list[str] = []

    # 1) 知乎搜索
    print("-" * 72)
    print("[1/5] 知乎搜索  zhihu_search")
    print("-" * 72)
    try:
        items = await zhihu_search("地瓜 红薯 干瓤 稀瓤 区别", count=5,
                                   sort_by=SORT_VOTE_DESC)
        print(f"返回 {len(items)} 条\n")
        for i, it in enumerate(items, 1):
            print(f"  [{i}] {it['Title'][:60]}")
            print(f"      作者：{it['AuthorName']}  赞：{it['VoteUpCount']}  评论：{it['CommentCount']}")
            print(f"      正文：{it['ContentText'][:80]}")
            print(f"      URL ：{it['Url']}")
            if it["Comments"]:
                print(f"      评论片段：{it['Comments'][0][:50]}")
            print()
            if it["Url"]:
                urls_seen.append(it["Url"])
        if not items:
            failures.append("知乎搜索返回 0 条")
    except ZhihuError as exc:
        print(f"  失败：{exc}\n")
        failures.append(f"知乎搜索：{exc}")

    # 2) 全网搜索
    print("-" * 72)
    print("[2/5] 全网搜索  global_search")
    print("-" * 72)
    try:
        items = await global_search("红薯 英文 sweet potato 品种", count=5)
        print(f"返回 {len(items)} 条\n")
        for i, it in enumerate(items, 1):
            print(f"  [{i}] {it['Title'][:60]}")
            print(f"      作者/来源：{it['AuthorName']}  权威度：{it['AuthorityLevel']}")
            print(f"      正文：{it['ContentText'][:80]}")
            print(f"      URL ：{it['Url']}\n")
        if not items:
            failures.append("全网搜索返回 0 条")
    except ZhihuError as exc:
        print(f"  失败：{exc}\n")
        failures.append(f"全网搜索：{exc}")

    # 3) 直答（候选生成，验证能出 JSON）
    print("-" * 72)
    print("[3/5] 直答  zhida  (候选生成提示词，要求只输出 JSON)")
    print("-" * 72)
    try:
        reply = await zhida(_CANDIDATE_PROMPT % _DEMO_QUERY, model=MODEL_FAST)
        print(f"原始回复（前 200 字）：{reply[:200]}\n")
        parsed = parse_json_reply(reply)
        cands = parsed.get("candidates") or []
        print(f"  解析成功：category={parsed.get('category')}  候选 {len(cands)} 个")
        for c in cands:
            if isinstance(c, dict):
                print(f"    - {c.get('name')}  conf={c.get('confidence')}  {str(c.get('reason'))[:40]}")
        clarify = parsed.get("clarify")
        if isinstance(clarify, dict):
            print(f"  追问：{clarify.get('question')}  {clarify.get('options')}")
        print()
        if not cands:
            failures.append("直答未产出候选")
    except ZhihuError as exc:
        print(f"  失败：{exc}\n")
        failures.append(f"直答：{exc}")

    # 4) 问题回答（用第 1 步真实返回的问题链接，不自己编）
    print("-" * 72)
    print("[4/5] 问题回答  question_answers")
    print("-" * 72)
    q_url = ""
    for u in urls_seen:
        base = u.split("?")[0]
        if "/question/" not in base:
            continue
        # 回答链接（/question/{qid}/answer/{aid}）截回问题链接
        if "/answer/" in base:
            base = base.split("/answer/")[0]
        q_url = base
        break
    if not q_url:
        print("  跳过：第 1 步未返回可用的 /question/ 链接（不编造链接）\n")
        failures.append("问题回答：无真实问题链接可测")
    else:
        print(f"  使用第 1 步返回的真实问题链接：{q_url}")
        try:
            result = await question_answers(q_url, offset=0, limit=5)
            print(f"  返回 {len(result['items'])} 条，分页：{result['paging']}\n")
            for i, it in enumerate(result["items"], 1):
                print(f"  [{i}] {it['Summary'][:80]}")
                print(f"      URL ：{it['Url']}\n")
            if not result["items"]:
                failures.append("问题回答返回 0 条")
        except ZhihuError as exc:
            print(f"  失败：{exc}\n")
            failures.append(f"问题回答：{exc}")

    # 5) 热榜
    print("-" * 72)
    print("[5/5] 热榜  hot_list")
    print("-" * 72)
    try:
        items = await hot_list(limit=3)
        print(f"返回 {len(items)} 条（服务端可能忽略 limit，固定返回 30 条）\n")
        for i, it in enumerate(items[:3], 1):
            print(f"  [{i}] {it['Title'][:60]}")
            print(f"      URL ：{it['Url']}\n")
        if len(items) > 3:
            print(f"  （其余 {len(items) - 3} 条省略）\n")
        if not items:
            failures.append("热榜返回 0 条")
    except ZhihuError as exc:
        print(f"  失败：{exc}\n")
        failures.append(f"热榜：{exc}")

    # URL 真实性检查
    print("=" * 72)
    print("URL 真实性检查")
    print("=" * 72)
    bad = [u for u in urls_seen if not _is_zhihu_url(u)]
    print(f"  知乎搜索返回 URL 共 {len(urls_seen)} 条，全部为 zhihu.com 域：{not bad}")
    if bad:
        print(f"  异常 URL：{bad}")
        failures.append("存在非知乎域 URL")

    print("\n" + "=" * 72)
    if failures:
        print(f"自测结果：未通过（{len(failures)} 项）")
        for f in failures:
            print(f"  - {f}")
    else:
        print("自测结果：全部通过")
    print("=" * 72)
    return len(failures)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_selftest()))
