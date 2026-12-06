# 话到嘴边 · Tip of the Tongue

> 说不清名字，也该得到一个像样的答案。

用一句大白话描述你想不起名字的东西——食物、歌、文件、记忆、物件——
系统给出一张结构化知识卡，卡上每一条结论都挂着知乎原文链接。

**知乎黑客松 S3 · 湾区共创季** ｜ 赛道一：AI × 知识与探索

---

## 快速开始

### 1. 环境要求

| 项 | 要求 |
|---|---|
| Python | 3.11+（开发环境为 3.12） |
| 依赖 | `fastapi` `uvicorn` `httpx`，仅此三个 |
| 浏览器 | 任意现代浏览器（需支持 EventSource） |
| 网络 | 能访问 `developer.zhihu.com` |

```bash
pip install fastapi uvicorn httpx
```

### 2. 配置密钥

Access Secret **只从环境变量读取**，不写进任何文件、不打印到日志。

```bash
# Windows PowerShell
$env:ZHIHU_ACCESS_SECRET = "你的密钥"

# Windows CMD
set ZHIHU_ACCESS_SECRET=你的密钥

# macOS / Linux
export ZHIHU_ACCESS_SECRET="你的密钥"
```

密钥在 <https://developer.zhihu.com/profile> 申请。
注意：**未实名账号每日额度仅 10 次**，实名后为 5000 次（搜索）/ 100 次（直答）。

### 3. 启动

**Windows 用户直接双击 `启动.bat`** —— 自动起服务并打开浏览器。

或手动启动：

```bash
python -m uvicorn server:app --port 8000
# 打开 http://127.0.0.1:8000
```

---

## 演示前必做：缓存预热

直答接口有日配额（100 次）和分钟级频率限制，**演示前务必预热**，
否则现场可能撞上 429 退避，等待十几秒。

```bash
# 自检：只校验缓存，不打接口，零消耗
python prewarm.py --check

# 预热：5 个品类各跑一次真实检索并落盘
python prewarm.py --live

# 只预热某几个品类
python prewarm.py --live song object

# 排除已放弃的品类后再判定（不让它卡住门禁）
python prewarm.py --check --exclude song

# 只清某条运行时缓存（录屏半预热：让这一条走实时检索）
python prewarm.py --drop gadi
```

**三档判定**

| 等级 | 标准 | 用途 |
|---|---|---|
| 饱满 | ≥4 块非空 且 出处 ≥10 | 主演示镜头 |
| 可用 | ≥3 块非空 且 出处 ≥8 | 快切镜头 |
| 不合格 | 其余 | **门禁只拦这一档** |

`--check` 输出状态表，**无「不合格」行才允许录屏**：

```
  品类       缓存文件              品类key  区块  出处  跨语言  标签  判定
  ------------------------------------------------------------------------
  食物       demo_gadi.json       food    5/5    20     4    ✓   饱满
            └─ 可做主演示
  文件       demo_file.json       doc     3/5    15     1    ✓   可用
            └─ 建议作快切镜头
  歌        demo_song.json       -         -     -     -      -   已排除
  ------------------------------------------------------------------------
  统计：饱满 2 · 可用 1 · 不合格 0
  总判定：通过，可以录屏
```

退出码：通过为 `0`，存在不合格项为 `1`（可用于脚本门禁）。

---

## 测试

所有测试脚本**默认走缓存回放，零接口消耗**；打真实接口必须显式加 `--live`。

| 脚本 | 用途 | 消耗 |
|---|---|---|
| `python prewarm.py --check` | 演示前自检 | 零 |
| `python -m core.zhihu` | 五个接口连通性自测 | 约 12 次 |
| `python qa_categories.py` | 品类卡片校验（回放） | 零 |
| `python qa_categories.py --live` | 品类真跑 | 每品类约 4 次直答 |
| `python qa_labels.py` | 品类标签渲染截图 | 零 |
| `python qa_stage4.py <url>` | 追问链路回归 | 约 10 次 |

查额度：

```bash
zhihu-cli quota
```

---

## 目录结构

```
话到嘴边/
├─ server.py            FastAPI 入口：/api/health /ask /confirm /stream /about
├─ prewarm.py           缓存预热与演示前自检
├─ 启动.bat             Windows 一键启动
├─ core/
│  ├─ zhihu.py          知乎开放平台封装（唯一 HTTP 出口）
│  ├─ pipeline.py       六步编排 S1→S2b→S2→S3→S4→S5→S6
│  ├─ schemas.py        品类配置表（五品类 × 六区块，唯一事实源）
│  └─ cache.py          文件缓存，TTL 24h
├─ web/                 前端：原生 HTML/CSS/JS，无构建步骤
├─ static/about.html    作品说明页
├─ data/
│  ├─ demo_*.json       五品类演示缓存
│  └─ cache/            运行时缓存（不进仓库）
└─ qa/                  验收截图与报告
```

---

## 接口与额度

| 能力 | 接口 | 日额度（实名） | 本项目用法 |
|---|---|---:|---|
| 知乎搜索 | `/api/v1/content/zhihu_search` | 5000 | 主力，S2/S2b/S5 |
| 全网搜索 | `/api/v1/content/global_search` | 5000 | S5 跨语言 |
| 直答 | `/v1/chat/completions` | **100** | S1/S2b/S6，瓶颈所在 |
| 问题回答 | `/api/v1/content/question_answers` | 100 | 备用 |
| 热榜 | `/api/v1/content/hot_list` | 100 | 未使用 |

单次完整查询消耗 **10–12 次**接口调用，其中直答 3–4 次。

### 实测踩过的坑

- **`SortBy` 必须用冒号**：`VoteUpCount:desc`，空格写法返回 `10001`
- **全网搜索参数名是大写** `Query/Count`，文档示例的小写会被拒
- **知乎搜索并发 3 即触发 30001**，已用信号量压到 2 并做退避
- **直答并发 2 即 HTTP 429**（不是业务码），已串行化 + 最小间隔
- **热榜忽略 `limit`**，固定返回 30 条
- 知乎搜索返回自带 `CommentInfoList` 评论片段，**不额外消耗额度**

---

## 性能

| 指标 | 实测 |
|---|---:|
| 冷启动出卡 | 18s |
| 候选首次可见 | 7s |
| 缓存命中 | < 50ms |
| 单次接口调用 | 10–12 次 |

---

## 安全

- Access Secret 只从环境变量 `ZHIHU_ACCESS_SECRET` 读取
- 不写入任何文件、不打印到日志、不出现在前端响应
- `.gitignore` 已排除 `.env` 和 `data/cache/`
- 提交前可自检：`grep -r "$ZHIHU_ACCESS_SECRET" .` 应无命中

## 当前功能现状（与代码一致）

- 品类骨架：food / music / doc / media / object / person / symptom 七套预设 + general 兜底，六区块 key 不变
- 候选页：底部常驻「换一换」，排除本批实体后重新检索，换完仍是候选列表
- 追问：跨族校验、选项禁含答案词、「都不是，我自己挑」出口
- 记忆：前端保留最近三轮「原话 → 实体」，支持「刚才那家」这类指代；关系型追问给回答不套卡片，信息不足时明确说不知道
- 卡片底部：按品类给出知乎搜索深链（该挂什么科 / 去哪吃 / 4S店 / 哪买），不跳第三方平台
- 额度：单次完整查询约 10–12 次接口调用；演示走缓存回放，prewarm.py --check 全绿才录屏
