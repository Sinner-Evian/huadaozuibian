"""话到嘴边 —— 后端入口。

接口（见需求书第 5 节）：
  GET  /api/health
  POST /api/ask
  POST /api/confirm
  GET  /api/stream   SSE，供前端渐进渲染（候选先出先渲染，不等整卡）

前端静态文件在 web/ 下。运行：uvicorn server:app --port 8000
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from core import pipeline
from core.zhihu import has_secret

app = FastAPI(title="话到嘴边", version="0.1.0")

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
STATIC_DIR = BASE_DIR / "static"


class AskReq(BaseModel):
    query: str = Field(..., min_length=1)
    lang: str = "zh"


class ConfirmReq(BaseModel):
    query: str = Field(..., min_length=1)
    chosen: str = Field(..., min_length=1)
    lang: str = "zh"


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {"ok": True, "auth": has_secret()}


@app.post("/api/ask")
async def api_ask(req: AskReq) -> Any:
    try:
        return await pipeline.ask(req.query, req.lang)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@app.post("/api/confirm")
async def api_confirm(req: ConfirmReq) -> Any:
    try:
        return await pipeline.ask(req.query, req.lang, chosen=req.chosen)
    except ValueError as exc:
        return JSONResponse(status_code=400, content={"error": str(exc)})


@app.get("/api/stream")
async def api_stream(query: str, lang: str = "zh", chosen: str = "",
                     ctx: str = "", avoid: str = "") -> Any:
    """SSE 分段推送。用 GET 以便前端直接使用 EventSource。

    ctx：上文已确认的实体（前端取最近 2-3 条拼好传上来），
    用于解析"上一个那家""刚才那个"这类代词引用。
    """

    import time as _t
    import sys as _sys
    req_id = f"{int(_t.time() * 1000) % 100000}"
    t0 = _t.perf_counter()
    print(f"[stream {req_id}] 收到请求 chosen={chosen!r} query={query[:18]!r}",
          file=_sys.stderr, flush=True)

    async def gen():
        try:
            async for evt in pipeline.ask_stream(
                query, lang, chosen=chosen.strip() or None,
                ctx_text=ctx.strip(), avoid=avoid.strip(),
                use_cache=not avoid.strip()
            ):
                print(f"[stream {req_id}] {_t.perf_counter()-t0:6.1f}s {evt.get('type')}",
                      file=_sys.stderr, flush=True)
                yield f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"
        except Exception as exc:  # 兜底：任何异常都转成 error 事件，不中断连接
            payload = {"type": "error", "message": f"服务端异常：{exc}"}
            yield f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        finally:
            print(f"[stream {req_id}] 结束 总计 {_t.perf_counter()-t0:.1f}s",
                  file=_sys.stderr, flush=True)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/about")
@app.get("/about.html")
async def about() -> Any:
    """作品说明页。"""
    f = STATIC_DIR / "about.html"
    if not f.is_file():
        return JSONResponse(status_code=404, content={"error": "about.html 不存在"})
    return FileResponse(str(f), media_type="text/html; charset=utf-8")


if WEB_DIR.is_dir() and any(WEB_DIR.iterdir()):
    app.mount("/", StaticFiles(directory=str(WEB_DIR), html=True), name="web")
