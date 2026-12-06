/* 话到嘴边 —— 前端逻辑：四屏 + SSE 渐进渲染。原生 JS，无框架、无构建。 */
'use strict';

const $ = (id) => document.getElementById(id);

const EXAMPLES = [
  '街边铁桶里烤的，黄瓤，掰开流糖稀',
  '冬天东北街头卖的，橘色，皮坑坑洼洼不规整，烤着吃，有的干有的稀',
  '毕业典礼放的，节奏慢，男生唱的，歌词里有青春两个字',
  '奶奶辈用的，夹头发的，金属的，黑色的',
];

const STEP_WEIGHT = { s1: 25, s2b: 40, s2: 60, s5: 80, s6: 92 };

let currentQuery = '';
let busy = false;
let lastCandidates = [];
let queue = [];        // 多问题待办队列
let batchTotal = 0;    // 本批问题总数（含当前）
let history = [];      // 会话记忆：{ q: 原话, n: 确认实体 }

/* ───────────── 多问题拆分 ───────────── */

// 换行，或出现「另外/还有我…/顺便问/第二个问题」时拆开。
// 不要求前面是句号——用户常常一路用逗号连着说，卡太死就拆不出来。
const SPLIT_RE = /(?:\r?\n)+|另外(?!一半|一个说法|一方面)|还有我(?:想|问|要|记)|顺便问|第二个问题|再问一个/;

function splitQueries(raw) {
  const text = (raw || '').replace(/\r/g, '').trim();
  if (!text) return [];
  const parts = text.split(SPLIT_RE)
    .map((s) => s.trim().replace(/^(另外|还有|顺便问|顺便再问|第二个问题|再问一个)[，,：:]?/, '').trim())
    .filter((s) => s.length >= 4);
  return parts;
}

// 会话记忆：把最近几轮"原话 → 确认实体"喂给后端，用于解析"上一个那家"
function ctxText() {
  return history.slice(-3).map((h) => `${h.q} → ${h.n}`).join('；');
}

// 关系型追问的回答气泡（不走六区块卡片）
function renderAnswer(text) {
  const item = document.createElement('div');
  item.className = 'multi-item';
  item.innerHTML = `<div class="multi-q">追问 · ${escapeHtml(currentQuery)}</div>`
    + `<div class="ans-text">${escapeHtml(text)}</div>`;
  $('stack').appendChild(item);
  item.scrollIntoView({ behavior: 'smooth', block: 'center' });
  show('screen-input', true);
}

let multiMode = false;   // 双问并排模式
let forceCands = false;  // 「换一换」：只要候选，不直接出卡
let lastCardName = '';   // 上一张卡的实体名，换一换时要排除

function exitMulti() {
  multiMode = false;
  const s = $('stack');
  if (s) { s.classList.remove('multi'); s.innerHTML = ''; }
}

/* ───────────── 下一步：地图里搜，不编具体店名 ───────────── */

const U = {
  // 全部导流回知乎：这是知乎黑客松，不把用户送去别家
  zhihu: (kw) => 'https://www.zhihu.com/search?type=content&q=' + encodeURIComponent(kw),
};

function buildActions(card) {
  const cat = card.category || '';
  const name = card.name || '';
  const z = (q, label) => ({ label: '知乎 · ' + label, url: U.zhihu(q) });
  if (cat === 'symptom') {
    return [
      z(name + ' 挂什么科 看哪个科室', '该挂什么科'),
      z(name + ' 哪个医院 医生 推荐', '病友推荐的医院'),
      z(name + ' 治疗 经历 经验', '别人的就医经历'),
    ];
  }
  if (cat === 'food') {
    return [
      z(name + ' 哪里好吃 推荐', '大家推荐去哪吃'),
      z(name + ' 做法 正宗 怎么选', '怎么挑、怎么做'),
      z(name + ' 测评 踩坑', '真实测评与踩坑'),
    ];
  }
  if (cat === 'object' || cat === 'general') {
    // 按名称判断「下一步」到底是什么事，而不是一律套「哪里买」
    const has = (ws) => ws.some((w) => name.includes(w));
    if (has(['车', 'SUV', '轿车', '摩托', '新能源'])) {
      return [
        z(name + ' 4S店 哪里 试驾', '附近的4S店、试驾'),
        z(name + ' 落地价 优惠 多少钱', '落地价和优惠'),
        z(name + ' 车主 口碑 缺点', '车主真实口碑'),
      ];
    }
    if (has(['马桶', '冰箱', '空调', '洗衣机', '沙发', '床垫', '电视', '手机', '电脑', '耳机'])) {
      return [
        z(name + ' 哪里买 便宜 渠道', '哪买划算、什么渠道'),
        z(name + ' 怎么挑 选购 避坑', '怎么挑、避什么坑'),
        z(name + ' 使用体验 缺点', '用过的人怎么说'),
      ];
    }
    if (has(['药', '片', '胶囊', '膏', '喷剂'])) {
      return [
        z(name + ' 哪里买 药店 网上', '哪里能买到'),
        z(name + ' 副作用 注意事项', '吃之前要知道什么'),
        z(name + ' 效果 体验', '用过的人怎么说'),
      ];
    }
    return [
      z(name + ' 哪里买 推荐 渠道', '在哪买、什么渠道'),
      z(name + ' 怎么挑 避坑', '怎么挑、别踩坑'),
      z(name + ' 使用体验 测评', '真实使用体验'),
    ];
  }
  if (cat === 'doc') {
    return [
      z(name + ' 注意事项 避坑', '签之前要注意什么'),
      z('合同纠纷 律师 经验', '知乎上的法律经验'),
      z(name + ' 模板 范本', '更多范本'),
    ];
  }
  return [];
}

function renderActions(card) {
  const box = $('next-actions');
  const list = $('next-actions-list');
  if (!box || !list) return;
  const acts = buildActions(card);
  list.innerHTML = '';
  if (!acts.length) { box.hidden = true; return; }
  acts.forEach((a) => {
    const el = document.createElement('a');
    el.className = 'next-act';
    el.href = a.url;
    el.target = '_blank';
    el.rel = 'noopener';
    el.textContent = a.label;
    list.appendChild(el);
  });
  box.hidden = false;
}

function stackCurrentCard() {
  if (!multiMode && !queue.length) return false;
  const item = document.createElement('div');
  item.className = 'multi-item';
  item.innerHTML = `<div class="multi-q">问题 · ${escapeHtml(currentQuery)}</div>`
    + $('screen-card').innerHTML;
  // 克隆体必须去掉 id，否则后面的 $('blocks') 会命中这份副本，
  // 第二张卡就会画进上一张里
  item.querySelectorAll('[id]').forEach((el) => el.removeAttribute('id'));
  $('stack').appendChild(item);
  const next = queue.shift();
  if (next) {
    // 两问之间留点间隔，避免直答瞬时限流打出空候选
    setTimeout(() => run(next, ''), 4000);
  } else if (multiMode) {
    show('screen-card', false);
    $('stack').scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
  return true;
}

/* ───────────── 屏幕切换 ───────────── */

function show(id, on) {
  const el = $(id);
  if (el) el.hidden = !on;
}

function resetScreens() {
  ['screen-cands', 'screen-clarify', 'screen-card'].forEach((id) => show(id, false));
  $('cand-list').innerHTML = '';
  lastCandidates = [];
  $('blocks').innerHTML = '';
  $('source-list').innerHTML = '';
  $('card-meta').textContent = '';
}

function setProgress(pct) {
  show('progress-bar', pct > 0 && pct < 100);
  $('progress-fill').style.width = pct + '%';
}

function setStage(text) {
  show('stage-box', !!text);
  if (text) $('stage-text').textContent = text;
}

function escapeHtml(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* ───────────── 骨架屏 ───────────── */

function renderSkeleton(n) {
  const box = $('cand-list');
  box.innerHTML = '';
  for (let i = 0; i < n; i++) {
    const d = document.createElement('div');
    d.className = 'skeleton';
    d.innerHTML = '<div class="sk-line" style="width:32%"></div>' +
                  '<div class="sk-line" style="width:100%"></div>' +
                  '<div class="sk-line" style="width:76%"></div>';
    box.appendChild(d);
  }
  show('screen-cands', true);
}

/* ───────────── S2 候选 ───────────── */

function renderCandidates(list, showAllTip) {
  lastCandidates = list || [];
  const box = $('cand-list');
  box.innerHTML = '';
  // 候选为空多半是直答一时限流，给一个就地重试的出口，别让用户卡死
  if (!(list || []).length) {
    const tip = document.createElement('div');
    tip.className = 'cand-empty';
    tip.innerHTML = '这次没拿到候选，通常是接口一时限流。'
      + '<button class="btn-retry">重试这一次</button>';
    tip.querySelector('.btn-retry').addEventListener('click', () => run(currentQuery, ''));
    box.appendChild(tip);
    return;
  }
  if (showAllTip) {
    const tip = document.createElement('div');
    tip.className = 'cand-all-tip';
    tip.textContent = '下面是系统考虑过的全部候选，点任意一个直接出卡。';
    box.appendChild(tip);
  }
  (list || []).forEach((c) => {
    const pct = Math.round((c.confidence || 0) * 100);
    const el = document.createElement('div');
    el.className = 'cand';
    el.innerHTML = `
      <div class="cand-top">
        <span class="cand-name">${escapeHtml(c.name)}</span>
        <span class="cand-pct">匹配度 ${pct}%</span>
      </div>
      <div class="bar"><div class="bar-fill" style="width:${pct}%"></div></div>
      <div class="cand-stat">知乎 ${c.hits || 0} 条讨论 · 最高 ${c.top_vote || 0} 赞</div>
      ${c.sample ? `<div class="cand-quote">${escapeHtml(c.sample.slice(0, 110))}…</div>` : ''}
      ${c.top_url ? `<div class="cand-foot"><a class="src-link" href="${escapeHtml(c.top_url)}"
          target="_blank" rel="noopener">查看知乎原文 ↗</a></div>` : ''}
    `;
    // 点进候选 = 直接确认它
    el.addEventListener('click', (ev) => {
      if (ev.target.closest('a')) return;
      if (!busy) run(currentQuery, c.name);
    });
    box.appendChild(el);
  });
  show('screen-cands', true);
}

/* ───────────── S3 追问 ───────────── */

function renderClarify(cl) {
  $('clarify-q').textContent = cl.question || '它更接近下面哪一个？';
  const box = $('clarify-opts');
  box.innerHTML = '';
  (cl.options || []).forEach((opt) => {
    const b = document.createElement('button');
    b.className = 'opt-btn';
    b.textContent = opt;
    b.addEventListener('click', () => { if (!busy) run(currentQuery, opt); });
    box.appendChild(b);
  });
  show('screen-clarify', true);
  $('screen-clarify').scrollIntoView({ behavior: 'smooth', block: 'center' });
}

/* ───────────── S4 知识卡 ───────────── */

function linkTag(url) {
  return url
    ? `<a class="src-link" href="${escapeHtml(url)}" target="_blank" rel="noopener">来源 ↗</a>`
    : '';
}

function block(icon, title, rowsHtml) {
  if (!rowsHtml) return '';
  return `<section class="block">
      <h3 class="block-title"><span class="ico">${icon}</span>${title}</h3>
      <div class="rows">${rowsHtml}</div>
    </section>`;
}

// 区块标题与图标一律来自 card.block_labels（服务端按品类下发）。
// 这里只保留一份兜底，防止旧缓存没有该字段时渲染不出标题。
const FALLBACK_LABELS = {
  regions:   { label: '各地怎么叫',     icon: '🗺️' },
  varieties: { label: '有哪些种类',     icon: '🔧' },
  insider:   { label: '内行才知道的事', icon: '💡' },
  debates:   { label: '大家在争什么',   icon: '⚖️' },
  crosslang: { label: '换种语言怎么说', icon: '🌏' },
};

function labelOf(card, key) {
  const m = (card.block_labels || {})[key] || FALLBACK_LABELS[key] || {};
  return { label: m.label || '', icon: m.icon || '' };
}

function renderCard(res) {
  const c = res.card || {};
  $('card-name').textContent = c.name || '—';
  $('card-aliases').textContent = (c.aliases || []).length
    ? '又叫：' + c.aliases.join(' · ') : '';

  const parts = [];
  const L = (k) => labelOf(c, k);

  parts.push(block(L('regions').icon, L('regions').label,
    (c.regions || []).map((r) => `<div class="row">
        <div class="row-body"><span class="row-key">${escapeHtml(r.region)}</span>
          ${r.word ? `<div class="row-note">${escapeHtml(r.word)}</div>` : ''}</div>
        ${linkTag(r.url)}
      </div>`).join('')));

  parts.push(block(L('varieties').icon, L('varieties').label,
    (c.varieties || []).map((v) => `<div class="row">
        <div class="row-body"><span class="row-key">${escapeHtml(v.name)}</span>
          <div class="row-note">${escapeHtml(v.trait)}</div>
          ${v.best_for ? `<div class="row-sub">适合：${escapeHtml(v.best_for)}</div>` : ''}</div>
        ${linkTag(v.url)}
      </div>`).join('')));

  parts.push(block(L('insider').icon, L('insider').label,
    (c.insider || []).map((i) => `<div class="row">
        <div class="row-body">${escapeHtml(i.text)}
          <div class="row-sub">${escapeHtml(i.author || '知乎答主')}${
            i.vote ? ` · ${i.vote} 赞` : ''}</div></div>
        ${linkTag(i.url)}
      </div>`).join('')));

  parts.push(block(L('debates').icon, L('debates').label,
    (c.debates || []).map((d) => `<div class="row">
        <div class="row-body"><span class="row-key">${escapeHtml(d.title)}</span>
          ${d.stance_a ? `<div class="stance"><b>一方：</b>${escapeHtml(d.stance_a)}</div>` : ''}
          ${d.stance_b ? `<div class="stance"><b>另一方：</b>${escapeHtml(d.stance_b)}</div>` : ''}
        </div>${linkTag(d.url)}
      </div>`).join('')));

  parts.push(block(L('crosslang').icon, L('crosslang').label,
    (c.crosslang || []).map((x) => `<div class="row">
        <div class="row-body"><span class="row-key">${escapeHtml(x.term)}</span>
          <span class="row-sub">（${escapeHtml(x.lang)}）</span>
          ${x.note ? `<div class="row-note">${escapeHtml(x.note)}</div>` : ''}</div>
        ${linkTag(x.url)}
      </div>`).join('')));

  $('blocks').innerHTML = parts.filter(Boolean).join('');

  $('source-list').innerHTML = (c.sources || []).map((s) =>
    `<li><a class="src-link" href="${escapeHtml(s.url)}" target="_blank"
       rel="noopener">${escapeHtml(s.title || s.url)}</a>
       ${s.vote ? `<span class="vote-chip">${s.vote} 赞</span>` : ''}</li>`).join('');

  const m = res.meta || {};
  $('card-meta').textContent =
    `${m.cached ? '缓存命中' : '实时检索'} · 接口调用 ${m.api_calls || 0} 次 · 耗时 ${m.elapsed_sec || 0}s` +
    ((m.warnings || []).length ? ` · ${m.warnings.length} 条降级提示` : '');

  show('screen-card', true);
  lastCardName = c.name || '';
  renderActions(c);
  if (c.name) history.push({ q: currentQuery, n: c.name });
  // 多问题：先把这张卡摞到上面，再自动跑下一问
  if (stackCurrentCard()) return;
  $('screen-card').scrollIntoView({ behavior: 'smooth', block: 'start' });
}

function renderError(msg) {
  queue = [];   // 出错就停掉多问题队列，避免连续失败刷屏
  const box = $('cand-list');
  box.innerHTML = `<div class="err">${escapeHtml(msg)}</div>`;
  show('screen-cands', true);
}

/* ───────────── 主流程：SSE 渐进渲染 ───────────── */

function run(query, chosen, avoid) {
  if (!query || busy) return;
  busy = true;
  currentQuery = query;
  forceCands = !!avoid;          // 「换一换」时只给候选，不直接出卡
  $('btn-ask').disabled = true;

  resetScreens();
  setProgress(8);
  setStage(chosen ? `正在深挖「${chosen}」` : '正在生成候选');
  renderSkeleton(3);

  const url = `/api/stream?query=${encodeURIComponent(query)}` +
              `&lang=${encodeURIComponent($('lang').value)}` +
              (chosen ? `&chosen=${encodeURIComponent(chosen)}` : '') +
              (ctxText() ? `&ctx=${encodeURIComponent(ctxText())}` : '') +
              (avoid ? `&avoid=${encodeURIComponent(avoid)}` : '');
  const es = new EventSource(url);

  const finish = () => { es.close(); busy = false; $('btn-ask').disabled = false; };

  es.onmessage = (ev) => {
    let d;
    try { d = JSON.parse(ev.data); } catch (_) { return; }

    if (d.type === 'stage') {
      setStage(d.text);
      setProgress(STEP_WEIGHT[d.step] || 50);
    } else if (d.type === 'candidates') {
      // 候选先出就渲染，不等整卡
      renderCandidates(d.candidates);
      setProgress(70);
    } else if (d.type === 'clarify') {
      // 缓存命中时可能直接收到 clarify 而没有先收到 candidates，
      // 这里兜底记住候选，保证「都不是，我自己挑」有东西可展开
      if (d.candidates && d.candidates.length) { lastCandidates = d.candidates; }
      renderClarify(d.clarify || {});
      setStage('');
      setProgress(100);
      setTimeout(() => setProgress(0), 500);
      finish();
    } else if (d.type === 'answer') {
      renderAnswer(d.text || '');
      setStage('');
      setProgress(100);
      setTimeout(() => setProgress(0), 500);
      finish();
    } else if (d.type === 'card') {
      if (forceCands) {
        // 换一换：拿到的是新一批候选，展开给用户挑，不直接落卡
        renderCandidates(lastCandidates, true);
        setStage('');
        setProgress(100);
        setTimeout(() => setProgress(0), 500);
        finish();
        return;
      }
      renderCard(d.result || {});
      setStage('');
      setProgress(100);
      setTimeout(() => setProgress(0), 500);
      finish();
    } else if (d.type === 'error') {
      renderError(d.message || '出错了');
      setStage('');
      setProgress(0);
      finish();
    }
  };

  es.onerror = () => {
    if (busy) { renderError('连接中断，请重试'); setStage(''); setProgress(0); }
    finish();
  };
}

/* ───────────── 初始化 ───────────── */

function init() {
  const box = $('examples');
  EXAMPLES.forEach((t) => {
    const b = document.createElement('button');
    b.className = 'ex-tag';
    b.textContent = t.length > 17 ? t.slice(0, 17) + '…' : t;
    b.title = t;
    b.addEventListener('click', () => { $('query').value = t; });
    box.appendChild(b);
  });

  const ask = () => {
    const val = $('query').value.trim();
    if (!val) return;
    // 一次只答一个问题：多问会让检索额度互相抢，答得都不准
    exitMulti();
    queue = [];
    batchTotal = 1;
    run(val, '');
  };

  $('btn-swap').addEventListener('click', () => {
    // 候选页上的「换一换」：把这一批全部排除，重新要一批
    const names = lastCandidates.map((x) => x.name).filter(Boolean);
    run(currentQuery, '', Array.from(new Set(names)).join(','));
  });

  $('btn-ask').addEventListener('click', ask);
  $('query').addEventListener('keydown', (e) => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') ask();
  });
  $('btn-none').addEventListener('click', () => {
    show('screen-clarify', false);
    renderCandidates(lastCandidates, true);
    $('screen-cands').scrollIntoView({ behavior: 'smooth', block: 'start' });
  });

  $('btn-restart').addEventListener('click', () => {
    resetScreens();
    $('query').value = '';
    $('query').focus();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  });

  fetch('/api/health')
    .then((r) => r.json())
    .then((d) => {
      const dot = $('auth-dot');
      dot.className = 'dot ' + (d.auth ? 'ok' : 'bad');
      dot.title = d.auth ? '凭证已配置' : '凭证缺失';
    })
    .catch(() => {});
}

document.addEventListener('DOMContentLoaded', init);

// 供自动化验收驱动渲染（不触发真实接口调用）
window.__renderCandidates = renderCandidates;
window.__renderClarify = renderClarify;
window.__renderCard = renderCard;
