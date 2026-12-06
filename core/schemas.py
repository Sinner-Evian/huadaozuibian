"""品类配置表：品类 → 六区块语义 + 显示标签 + S5 检索词。

设计约束（来自需求方）：
  - 六区块 key 一律不改：regions / varieties / insider / debates / crosslang。
    前端、缓存、QA 结构全部保持兼容。
  - 变的是每个 key 在不同品类下的**语义、显示标签、检索词**。
  - S1 的 category 必须落到以下 key 之一：
    food / music / doc / media / object / person / symptom / general。

为什么这么设计：
  「歌」失败的根因不是提示词措辞，而是卡片骨架被实物硬编码——
  对一首歌问「各地叫法」「有哪些品种」「怎么挑怎么选」没有意义，
  模型遵守"找不到依据就返回空数组"的铁律，于是六区块全空。
  这里把骨架参数化，让同一套 key 在不同品类下承载不同语义。

为什么要 general 兜底：
  品类永远配不完（明星、症状、方言、法规、乐器……）。
  general 用领域中立的措辞覆盖所有没预设过的领域，
  宁可标签普通，也不能让「身体不舒服」被问「各地怎么叫」。
"""

from __future__ import annotations

from typing import Any

BLOCK_KEYS = ("regions", "varieties", "insider", "debates", "crosslang")

# 兜底必须是领域中立的，不能是 object——否则没见过的领域会被当物品问话。
DEFAULT_CATEGORY = "general"

# 旧 key → 新 key。历史缓存里存的是 song/file/memory，这里做兼容映射。
CATEGORY_ALIASES = {
    "song": "music",
    "music": "music",
    "file": "doc",
    "doc": "doc",
    "document": "doc",
    "memory": "media",
    "media": "media",
    "food": "food",
    "object": "object",
    "thing": "object",
    # 人物 / 明星
    "person": "person", "people": "person", "celebrity": "person",
    "star": "person", "artist": "person", "figure": "person",
    "人物": "person", "明星": "person", "艺人": "person",
    # 身体不适 / 症状（只做信息梳理，不做诊断）
    "symptom": "symptom", "health": "symptom", "medical": "symptom",
    "症状": "symptom", "身体": "symptom", "不适": "symptom",
    # 兜底
    "general": "general", "other": "general", "unknown": "general",
}


# ---------------------------------------------------------------- 配置表

SCHEMAS: dict[str, dict[str, Any]] = {
    # ── 食物 ──────────────────────────────────────────────
    "food": {
        "display": "食物",
        "labels": {
            "regions": "各地怎么叫",
            "varieties": "有哪些品种",
            "insider": "内行才知道的事",
            "debates": "大家在争什么",
            "crosslang": "换种语言怎么说",
        },
        "icons": {
            "regions": "🗺️", "varieties": "🌱", "insider": "💡",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "不同地区对它的叫法差异",
            "varieties": "常见品种及其口感、外观差异",
            "insider": "挑选、保存、吃法上的门道",
            "debates": "关于它的常见争论或认知分歧",
            "crosslang": "英文或其他语言的说法，以及翻译不对等之处",
        },
        "probes": {
            "regions": "{e} 各地叫法 方言",
            "varieties": "{e} 品种 区别",
            "insider": "{e} 怎么挑 怎么选 内行",
            "crosslang": "{e} 英文 怎么说",
        },
        "search_hint": "好吃吗 做法 品种",
    },

    # ── 音乐 ──────────────────────────────────────────────
    "music": {
        "display": "音乐",
        "labels": {
            "regions": "在哪些场合被唱起",
            "varieties": "不同版本与翻唱",
            "insider": "关于这首歌的门道",
            "debates": "听众在争什么",
            "crosslang": "外语版与译名",
        },
        "icons": {
            "regions": "🎪", "varieties": "🎚️", "insider": "🎧",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "这首歌常出现的场合、年代、人群（毕业礼、KTV、某年春晚等）",
            "varieties": "原唱与翻唱、现场版、改编版、影视版之间的差异",
            "insider": "创作背景、歌词含义、编曲细节、作者的说法",
            "debates": "关于它的争论：是否过誉、翻唱与原唱之争、歌词解读分歧",
            "crosslang": "外语原版、外语翻唱、译名差异",
        },
        "probes": {
            "regions": "{e} 毕业 婚礼 场合 什么时候听",
            "varieties": "{e} 翻唱 原唱 版本 现场版",
            "insider": "{e} 创作背景 歌词 含义",
            "crosslang": "{e} 英文版 英文名 翻唱",
        },
        "search_hint": "歌名 歌词 这首歌",
    },

    # ── 文件 / 文档 ───────────────────────────────────────
    "doc": {
        "display": "文件",
        "labels": {
            "regions": "不同场景下的版本",
            "varieties": "常见模板与格式",
            "insider": "签之前要注意什么",
            "debates": "容易起纠纷的条款",
            "crosslang": "外文版与术语",
        },
        "icons": {
            "regions": "📍", "varieties": "📄", "insider": "⚠️",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "不同地区、平台或用途下该文件的差异版本",
            "varieties": "常见的模板类型、格式、必备条款构成",
            "insider": "填写或签署时的注意事项、常见坑",
            "debates": "实务中容易产生纠纷或争议的条款",
            "crosslang": "英文或双语版本、专业术语对照",
        },
        "probes": {
            "regions": "{e} 哪里下载 版本 范本",
            "varieties": "{e} 模板 格式 必备条款",
            "insider": "{e} 注意事项 坑 怎么签",
            "crosslang": "{e} 英文 中英文对照",
        },
        "search_hint": "模板 范本 怎么写",
    },

    # ── 影视 / 回忆内容 ───────────────────────────────────
    "media": {
        "display": "影视与记忆",
        "labels": {
            "regions": "在哪播过、哪代人看过",
            "varieties": "系列作品与版本",
            "insider": "考据与冷知识",
            "debates": "观众在争什么",
            "crosslang": "原名与各地译名",
        },
        "icons": {
            "regions": "📺", "varieties": "🎬", "insider": "🔍",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "播出的频道、年代、覆盖的观众群体",
            "varieties": "同系列的不同作品、续作、重制版、不同配音版本",
            "insider": "制作背景、原作出处、容易记错的细节考据",
            "debates": "关于它的争论：童年滤镜、改编是否成功、细思极恐解读",
            "crosslang": "原版名称与中文译名、各地译名差异",
        },
        "probes": {
            "regions": "{e} 哪一年 哪个台 童年 回忆",
            "varieties": "{e} 系列 第几部 版本 配音",
            "insider": "{e} 原著 制作 冷知识 考据",
            "crosslang": "{e} 英文名 原名 译名",
        },
        "search_hint": "小时候 回忆 是什么 叫什么",
    },

    # ── 物品 ──────────────────────────────────────────────
    "object": {
        "display": "物品",
        "labels": {
            "regions": "各地怎么叫",
            "varieties": "有哪些种类",
            "insider": "用起来的门道",
            "debates": "大家在争什么",
            "crosslang": "换种语言怎么说",
        },
        "icons": {
            "regions": "🗺️", "varieties": "🔧", "insider": "💡",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "不同地区、不同年代对它的叫法",
            "varieties": "常见款式、材质、规格上的区别",
            "insider": "使用技巧、挑选门道、替代方案",
            "debates": "关于它的争论或常见误解",
            "crosslang": "英文或其他语言的说法",
        },
        "probes": {
            "regions": "{e} 叫什么 方言 老家",
            "varieties": "{e} 种类 材质 款式 区别",
            "insider": "{e} 怎么用 技巧 挑选",
            "crosslang": "{e} 英文 怎么说",
        },
        "search_hint": "是什么 名字 用途",
    },

    # ── 人物 / 明星 ───────────────────────────────────────
    "person": {
        "display": "人物",
        "labels": {
            "regions": "不同圈层怎么称呼",
            "varieties": "容易混淆的相似者",
            "insider": "关于 TA 的冷知识",
            "debates": "口碑与争议",
            "crosslang": "外文名与海外认知",
        },
        "icons": {
            "regions": "🏷️", "varieties": "👥", "insider": "💡",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "本名、艺名、外号、粉丝称呼等不同叫法",
            "varieties": "长相或路线相近、常被认错的其他人及其区分点",
            "insider": "出道经历、代表作、容易被忽略的履历细节",
            "debates": "关于实力、人设、作品的评价分歧",
            "crosslang": "外文名、海外译名、在国际上的认知度",
        },
        "probes": {
            "regions": "{e} 本名 艺名 外号 怎么称呼",
            "varieties": "{e} 长得像 撞脸 类似 区别",
            "insider": "{e} 出道 代表作 经历 冷知识",
            "crosslang": "{e} 英文名 外文名",
        },
        "search_hint": "是谁 演过 唱过 作品",
    },

    # ── 身体不适 / 症状（只梳理信息，不做诊断）─────────────
    "symptom": {
        "display": "身体状况",
        "labels": {
            "regions": "别人怎么描述这种感觉",
            "varieties": "可能相关的几种情况",
            "insider": "医生和有经验的人怎么说",
            "debates": "说法分歧与要不要就医",
            "crosslang": "英文怎么描述",
        },
        "icons": {
            "regions": "🗣️", "varieties": "🔍", "insider": "🩺",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "同样感觉在不同人、不同地区的通俗说法",
            "varieties": "症状相似但成因不同的几种情况，以及区分点",
            "insider": "医生、患者、有亲身经历者的判断与提醒",
            "debates": "要不要就医、挂哪个科、常见误判的争论",
            "crosslang": "英文里对应的症状词与就诊表达",
        },
        "probes": {
            "regions": "{e} 是什么感觉 怎么描述",
            "varieties": "{e} 可能是什么 原因 区别",
            "insider": "{e} 医生 怎么办 经验",
            "crosslang": "{e} 英文 怎么说 symptom",
        },
        "search_hint": "症状 疼 不舒服 挂什么科",
    },

    # ── 兜底：领域中立，覆盖所有没预设过的领域 ─────────────
    "general": {
        "display": "综合",
        "labels": {
            "regions": "不同说法与称呼",
            "varieties": "相近或易混的事物",
            "insider": "内行才知道的事",
            "debates": "大家在争什么",
            "crosslang": "换种语言怎么说",
        },
        "icons": {
            "regions": "🏷️", "varieties": "🔀", "insider": "💡",
            "debates": "⚖️", "crosslang": "🌏",
        },
        "semantics": {
            "regions": "同一事物的不同叫法、说法、写法",
            "varieties": "相似、相关、容易被混淆的其他事物及区分点",
            "insider": "只有熟悉该领域的人才清楚的要点",
            "debates": "围绕它的争论、分歧或常见误解",
            "crosslang": "其他语言里的说法与翻译难点",
        },
        "probes": {
            "regions": "{e} 叫什么 说法 别名",
            "varieties": "{e} 类似 区别 容易混淆",
            "insider": "{e} 内行 要点 注意事项",
            "crosslang": "{e} 英文 怎么说",
        },
        "search_hint": "是什么 叫什么 区别",
    },
}


# ---------------------------------------------------------------- 访问器

def normalize(category: str | None) -> str:
    """把 S1 返回的 category 归一到五个 key 之一；无法识别时用默认。"""
    key = (category or "").strip().lower()
    return CATEGORY_ALIASES.get(key, DEFAULT_CATEGORY)


def get(category: str | None) -> dict[str, Any]:
    return SCHEMAS[normalize(category)]


def labels(category: str | None) -> dict[str, str]:
    """区块显示标签。前端按这个渲染标题，不再硬编码实物措辞。"""
    return dict(get(category)["labels"])


def icons(category: str | None) -> dict[str, str]:
    return dict(get(category)["icons"])


def block_labels(category: str | None) -> dict[str, dict[str, str]]:
    """写入 card.block_labels 的结构：{key: {"label":..., "icon":...}}。"""
    s = get(category)
    return {k: {"label": s["labels"][k], "icon": s["icons"][k]}
            for k in BLOCK_KEYS}


def probes(category: str | None, entity: str) -> list[tuple[str, str]]:
    """S5 的检索词。debates 不在其中——它复用 S2 已取回的证据。"""
    p = get(category)["probes"]
    return [(k, p[k].format(e=entity))
            for k in ("regions", "varieties", "insider")]


def crosslang_probe(category: str | None, entity: str) -> str:
    return get(category)["probes"]["crosslang"].format(e=entity)


def search_hint(category: str | None) -> str:
    return get(category)["search_hint"]


def semantics_text(category: str | None) -> str:
    """供 S6 提示词使用：逐区块说明该填什么。"""
    s = get(category)
    lines = []
    for k in BLOCK_KEYS:
        lines.append(f'  "{k}"（{s["labels"][k]}）：{s["semantics"][k]}')
    return "\n".join(lines)
