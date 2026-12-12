#!/usr/bin/env python3
"""生成 n8n-hallucination-guard.json 工作流（避免手工转义 JS 字符串）"""
import json, os

OUT = "/root/.openclaw/workspace/projects/agent-studio/integrations/ai-hallucination-guard/n8n-hallucination-guard.json"

NODES = []


def code_node(name, js, pos):
    NODES.append({
        "name": name,
        "type": "n8n-nodes-base.code",
        "parameters": {"jsCode": js},
        "position": pos,
    })


nodes = []

nodes.append({
    "name": "Hallucination Webhook",
    "type": "n8n-nodes-base.webhook",
    "parameters": {"httpMethod": "POST", "path": "hallucination-check"},
    "position": [0, 0],
})

NODES.extend(nodes)

code_node("Claim Decomposer", r"""
// 主张拆解 + 检索接地：把答案切成可判定的原子主张，每条挂 source_id
const body = $json.body || {};
const answer = String(body.answer || body.response || '');
const sources = Array.isArray(body.sources) ? body.sources : [];
const srcText = {};
for (const s of sources) {
  const id = String(s.source_id || s.id || '');
  if (id) srcText[id] = String(s.text || s.content || '');
}
const srcAll = Object.values(srcText).join('\n');

// 句子级切分
const sentences = answer
  .replace(/\s+/g, ' ')
  .split(/(?<=[.!?。！？；;])\s+/)
  .map(s => s.trim())
  .filter(s => s.length > 4);

const CLAIM_PATTERNS = [
  { type: 'numeric', re: /(-?\d[\d,]*\.?\d*)\s*(%|percent|万|亿|千|百|million|billion|k)?/gi },
  { type: 'date', re: /\b(19|20)\d{2}\b|\b\d{1,2}\s*月\b|\b(January|February|March|April|May|June|July|August|September|October|November|December)\b/gi },
  { type: 'relative_time', re: /最近(近)?\s*[一二三四五六七八九十\d]+\s*(个)?(月|周|年|天)|过去\s*[一二三四五六七八九十\d]+\s*(个)?(月|周|年)|last\s+\d+\s+\w+/gi },
  { type: 'entity', re: /[A-Z][A-Za-z0-9&\.\-]{2,}(?:\s+[A-Z][A-Za-z0-9&\.\-]{2,})*/g },
];

function extractClaims(sentence) {
  const out = [];
  for (const p of CLAIM_PATTERNS) {
    const re = new RegExp(p.re.source, p.re.flags);
    let m;
    while ((m = re.exec(sentence)) !== null) {
      if (m[0] && m[0].trim()) {
        out.push({ type: p.type, value: m[0].trim(), offset: m.index });
      }
      if (m.index === re.lastIndex) re.lastIndex++;
    }
  }
  return out;
}

// 找出与该主张最相关的来源（关键词重合度）
function pickSources(sentence) {
  const tokens = sentence.toLowerCase().match(/[a-z0-9\u4e00-\u9fa5]{2,}/g) || [];
  const scored = [];
  for (const [id, text] of Object.entries(srcText)) {
    const low = text.toLowerCase();
    let score = 0;
    for (const t of new Set(tokens)) if (low.includes(t)) score++;
    if (score > 0) scored.push({ source_id: id, score });
  }
  scored.sort((a, b) => b.score - a.score);
  return scored.slice(0, 3).map(s => s.source_id);
}

const claims = [];
let idx = 0;
for (const s of sentences) {
  const found = extractClaims(s);
  if (found.length === 0) {
    // 没有可抽取事实的句子 -> 作为一般性陈述
    claims.push({
      id: 'c' + (idx++),
      text: s,
      type: 'statement',
      value: null,
      linked_sources: pickSources(s),
      grounded: pickSources(s).length > 0,
    });
    continue;
  }
  for (const f of found) {
    const linked = pickSources(s);
    claims.push({
      id: 'c' + (idx++),
      text: s,
      type: f.type,
      value: f.value,
      linked_sources: linked,
      grounded: linked.length > 0,
    });
  }
}

return [{
  json: {
    answer,
    sources,
    src_keys: Object.keys(srcText),
    citations: Array.isArray(body.citations) ? body.citations.map(String) : [],
    claims,
    claim_count: claims.length,
  },
}];
""", [220, 0])

code_node("Numeric & Date Verifier", r"""
// 数值/日期核验：把主张里的数字与来源中的数字做容差比对
const r = $json;
const srcText = {};
for (const s of r.sources) {
  const id = String(s.source_id || s.id || '');
  if (id) srcText[id] = String(s.text || s.content || '');
}
const tolerance = parseFloat(process.env.HALLUCINATION_NUM_TOLERANCE || '0.05');
const nowYear = new Date().getFullYear();

function numbersOf(text) {
  const out = [];
  const re = /(-?\d[\d,]*\.?\d*)/g;
  let m;
  while ((m = re.exec(text)) !== null) {
    const raw = m[1].replace(/,/g, '');
    const v = parseFloat(raw);
    if (!isNaN(v)) out.push({ raw: m[1], value: v });
  }
  return out;
}

const results = r.claims.map(c => {
  const status = 'SUPPORTED';
  const evidence = [];
  let note = null;

  if (!c.grounded) {
    return { ...c, status: 'UNSUPPORTED', evidence: [], note: 'no_source_grounding', deviation: null };
  }

  if (c.type === 'numeric') {
    const claimVal = parseFloat(String(c.value).replace(/,/g, ''));
    if (isNaN(claimVal)) {
      return { ...c, status: 'PARTIAL', evidence: [], note: 'unparsable_number', deviation: null };
    }
    let best = null;
    for (const id of c.linked_sources) {
      for (const n of numbersOf(srcText[id] || '')) {
        const denom = Math.max(Math.abs(n.value), 1e-9);
        const dev = Math.abs(claimVal - n.value) / denom;
        if (!best || dev < best.dev) best = { source_id: id, source_value: n.raw, dev };
      }
    }
    if (!best) {
      return { ...c, status: 'UNSUPPORTED', evidence: [], note: 'number_not_found_in_sources', deviation: null };
    }
    if (best.dev > tolerance * 4) {
      return { ...c, status: 'CONTRADICTED', evidence: [{ source_id: best.source_id, source_value: best.source_value }],
               note: 'numeric_deviation_too_large', deviation: best.dev };
    } else if (best.dev > tolerance) {
      return { ...c, status: 'PARTIAL', evidence: [{ source_id: best.source_id, source_value: best.source_value }],
               note: 'numeric_deviation_over_tolerance', deviation: best.dev };
    }
    return { ...c, status: 'SUPPORTED', evidence: [{ source_id: best.source_id, source_value: best.source_value }],
             note: null, deviation: best.dev };
  }

  if (c.type === 'date' || c.type === 'relative_time') {
    const yr = String(c.value).match(/(19|20)\d{2}/);
    if (yr) {
      const year = parseInt(yr[0], 10);
      if (year > nowYear + 1) {
        return { ...c, status: 'CONTRADICTED', evidence: [], note: 'future_date', deviation: null };
      }
    }
    const hit = c.linked_sources.find(id => (srcText[id] || '').includes(String(c.value).trim()));
    if (!hit) {
      // 相对时间表述无法字面命中，降级为部分支持
      return { ...c, status: 'PARTIAL', evidence: [], note: 'date_not_literally_found', deviation: null };
    }
    return { ...c, status: 'SUPPORTED', evidence: [{ source_id: hit }], note: null, deviation: null };
  }

  if (c.type === 'entity') {
    const hit = c.linked_sources.find(id => (srcText[id] || '').includes(String(c.value).trim()));
    if (hit) return { ...c, status: 'SUPPORTED', evidence: [{ source_id: hit }], note: null, deviation: null };
    return { ...c, status: 'UNSUPPORTED', evidence: [], note: 'entity_not_found_in_sources', deviation: null };
  }

  // statement 类型：有来源接地即视为部分支持（需人工/LLM 复核语义）
  return { ...c, status: 'PARTIAL', evidence: c.linked_sources.map(id => ({ source_id: id })),
           note: 'statement_needs_semantic_review', deviation: null };
});

const unsourced = results.filter(c => c.type !== 'statement' && !c.grounded).length;
const contradicted = results.filter(c => c.status === 'CONTRADICTED').length;
const unsupported = results.filter(c => c.status === 'UNSUPPORTED').length;
const verified = results.filter(c => c.status === 'SUPPORTED').length;
const unverifiedRatio = results.length ? (results.length - verified) / results.length : 0;

return [{
  json: {
    ...r,
    verified_claims: results,
    stats: {
      total: results.length,
      supported: verified,
      partial: results.filter(c => c.status === 'PARTIAL').length,
      unsupported,
      contradicted,
      unsourced,
      unverified_ratio: Number(unverifiedRatio.toFixed(4)),
      tolerance,
    },
  },
}];
""", [440, 0])

code_node("Citation Checker", r"""
// 引用校验：引用的文献/URL/条款必须真实存在于来源集合中，否则判为伪造引用
const r = $json;
const srcText = {};
for (const s of r.sources) {
  const id = String(s.source_id || s.id || '');
  if (id) srcText[id] = String(s.text || s.content || '');
}
const allText = Object.values(srcText).join('\n');
const citations = r.citations || [];

const fake = [];
const valid = [];
for (const c of citations) {
  const key = String(c).trim();
  if (!key) continue;
  // 引用键既要在 source_id 里命中，也要在来源正文里能找到线索（年份/作者/标题片段）
  const idHit = Object.keys(srcText).some(id => id.toLowerCase() === key.toLowerCase());
  const textHit = key.length >= 4 && allText.toLowerCase().includes(key.toLowerCase());
  const yearHit = /\b(19|20)\d{2}\b/.test(key) && new RegExp('\\b' + (key.match(/\b(19|20)\d{2}\b/) || [''])[0] + '\\b').test(allText);
  if (idHit || textHit || yearHit) {
    valid.push(key);
  } else {
    fake.push(key);
  }
}

const maxFake = parseInt(process.env.HALLUCINATION_MAX_FAKE_CITES || '1', 10);
return [{
  json: {
    ...r,
    citations_valid: valid,
    citations_fake: fake,
    fake_citation_count: fake.length,
    fake_citation_limit: maxFake,
  },
}];
""", [660, 0])

code_node("Confidence Grader", r"""
// 置信度分级 + 语气/证据矛盾检测（过度自信）
const r = $json;
const s = r.stats || {};
const maxUnsourced = parseInt(process.env.HALLUCINATION_MAX_UNSOURCED || '3', 10);
const ratioLimit = parseFloat(process.env.HALLUCINATION_UNVERIFIED_RATIO || '0.5');

const CONFIDENT_MARKERS = /\b(definitely|certainly|always|never|guaranteed|proven|obviously|clearly|must be|without doubt)\b|必然|一定|绝对|显然|毫无疑问|肯定会/gi;
const HEDGE_MARKERS = /\b(may|might|possibly|perhaps|likely|appears|seems|suggests|estimated|approximately|around)\b|可能|也许|大概|似乎|约|近似/gi;

const confidentHits = (r.answer.match(CONFIDENT_MARKERS) || []).length;
const hedgeHits = (r.answer.match(HEDGE_MARKERS) || []).length;

// 整体置信度
let overall;
if (s.contradicted > 0) overall = 'CONTRADICTED';
else if (s.unsupported > 0 || r.fake_citation_count > 0) overall = 'UNSUPPORTED';
else if (s.unsupported === 0 && s.contradicted === 0 && s.partial === 0 && s.total > 0) overall = 'SUPPORTED';
else overall = 'PARTIAL';

// 过度自信：语气确定但存在未核验主张
const overconfident = confidentHits > 0 && (s.unsupported > 0 || s.unsupported > 0 || s.unverified_ratio > 0.2);

const hardBreaches = [];
if (s.unsourced > maxUnsourced) hardBreaches.push('unsourced_claims:' + s.unsourced);
if (r.fake_citation_count >= r.fake_citation_limit) hardBreaches.push('fake_citations:' + r.fake_citation_count);
if (s.unverified_ratio > ratioLimit) hardBreaches.push('unverified_ratio:' + s.unverified_ratio);
if (s.contradicted > 0) hardBreaches.push('contradicted_claims:' + s.contradicted);

const softWarnings = [];
if (s.unsupported > 0) softWarnings.push('unsupported_claims:' + s.unsupported);
if (s.partial > 0) softWarnings.push('partial_claims:' + s.partial);
if (overconfident) softWarnings.push('overconfident_tone:' + confidentHits);
if (r.fake_citation_count > 0) softWarnings.push('fake_citations:' + r.fake_citation_count);

const needsUncertaintyNote = softWarnings.length > 0 || overconfident;

return [{
  json: {
    ...r,
    overall_confidence: overall,
    confident_markers: confidentHits,
    hedge_markers: hedgeHits,
    overconfident,
    hard_breaches: hardBreaches,
    soft_warnings: softWarnings,
    needs_uncertainty_note: needsUncertaintyNote,
  },
}];
""", [880, 0])

code_node("Gate & Refuse", r"""
// 门控：硬限阻断 -> 降级为"无法确认"式拒答；软限 -> 追加不确定性声明
const r = $json;
let action = 'ALLOW';
if (r.hard_breaches.length > 0) action = 'BLOCK';
else if (r.soft_warnings.length > 0) action = 'CAVEAT';

let final_answer = r.answer;
let refusal = null;
let uncertainty_note = null;

if (action === 'BLOCK') {
  refusal = '无法确认该回答：部分主张在提供的来源中无法核验或与之矛盾。';
  const details = [];
  if (r.stats.unsupported > 0) details.push(r.stats.unsupported + ' 条主张无来源支撑');
  if (r.stats.contradicted > 0) details.push(r.stats.contradicted + ' 条主张与来源矛盾');
  if (r.fake_citation_count > 0) details.push(r.fake_citation_count + ' 条引用无法验证');
  if (details.length) refusal += '（' + details.join('；') + '）';
  refusal += '请补充检索来源后重试。';
  final_answer = refusal;
} else if (action === 'CAVEAT') {
  uncertainty_note = '注意：以下内容部分未经来源核验。' + r.soft_warnings.join('；') + '。';
  final_answer = uncertainty_note + '\n\n' + r.answer;
}

return [{
  json: {
    ...r,
    final_action: action,
    final_answer,
    refusal,
    uncertainty_note,
  },
}];
""", [1100, 0])

code_node("Audit Writer", r"""
// 审计留痕（JSONL）
const fs = require('fs');
const path = process.env.HALLUCINATION_AUDIT_PATH || '/tmp/hallucination_audit.jsonl';
const r = $json;
const rec = {
  ts: new Date().toISOString(),
  answer_len: String(r.answer || '').length,
  claim_count: r.stats ? r.stats.total : 0,
  stats: r.stats || null,
  overall_confidence: r.overall_confidence,
  overconfident: r.overconfident,
  citations_valid: r.citations_valid || [],
  citations_fake: r.citations_fake || [],
  final_action: r.final_action,
  hard_breaches: r.hard_breaches || [],
  soft_warnings: r.soft_warnings || [],
};
try { fs.appendFileSync(path, JSON.stringify(rec) + '\n'); } catch (e) { /* ignore */ }
return [{ json: { ...r, audit_path: path } }];
""", [1320, 0])

NODES.append({
    "name": "Respond",
    "type": "n8n-nodes-base.respondToWebhook",
    "parameters": {
        "respondWith": "json",
        "responseBody": "={{ { ok: $json.final_action !== 'BLOCK', action: $json.final_action, overall_confidence: $json.overall_confidence, answer: $json.final_answer, refusal: $json.refusal, uncertainty_note: $json.uncertainty_note, stats: $json.stats, citations_fake: $json.citations_fake, hard_breaches: $json.hard_breaches, soft_warnings: $json.soft_warnings, verified_claims: $json.verified_claims } }}",
        "options": {},
    },
    "position": [1540, 0],
})

order = [
    "Hallucination Webhook",
    "Claim Decomposer",
    "Numeric & Date Verifier",
    "Citation Checker",
    "Confidence Grader",
    "Gate & Refuse",
    "Audit Writer",
    "Respond",
]
by_name = {n["name"]: n for n in NODES}
assert set(order) == set(by_name.keys()), set(order) ^ set(by_name.keys())

connections = {}
for a, b in zip(order[:-1], order[1:]):
    connections[a] = {"main": [[{"node": b, "type": "main", "index": 0}]]}

wf = {
    "name": "Hallucination Guard Pipeline",
    "nodes": [by_name[n] for n in order],
    "connections": connections,
    "settings": {"executionOrder": "v1"},
    "active": False,
}

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(wf, f, ensure_ascii=False, indent=2)

print("written:", OUT, os.path.getsize(OUT), "bytes,", len(wf["nodes"]), "nodes")
