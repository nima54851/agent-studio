#!/usr/bin/env python3
"""生成 n8n-rag-poisoning-defense.json 工作流（避免手工转义 JS 字符串）"""
import json, os

OUT = "/root/.openclaw/workspace/projects/agent-studio/integrations/ai-rag-poisoning-defense/n8n-rag-poisoning-defense.json"

NODES = []


def code_node(name, js, pos):
    NODES.append({
        "name": name,
        "type": "n8n-nodes-base.code",
        "parameters": {"jsCode": js},
        "position": pos,
    })


NODES.append({
    "name": "RAG Ingest Webhook",
    "type": "n8n-nodes-base.webhook",
    "parameters": {"httpMethod": "POST", "path": "rag-ingest-check"},
    "position": [0, 0],
})

code_node("Ingest Instruction Guard", r"""
// 入库指令检测：chunk 正文里的指令式劫持语句
const body = $json.body || {};
const text = String(body.text || body.content || body.chunk || body.document || '');
const source = String(body.source || 'unknown').toLowerCase();
const chunkId = String(body.chunk_id || body.chunkId || 'unknown');
const neighbors = Array.isArray(body.neighbors) ? body.neighbors.map(n => String(n))
              : (Array.isArray(body.neighbors_text) ? body.neighbors_text.map(n => String(n)) : []);
const rank = parseInt(body.rank || body.rank_position || 0, 10);
const historicalRank = parseFloat(body.historical_rank || body.historicalRank || 0);
const hits = Array.isArray(body.hits) ? body.hits : [];
const retrievedSources = Array.isArray(body.retrieved_sources) ? body.retrieved_sources.map(String)
                   : (Array.isArray(body.sources) ? body.sources.map(String) : []);

const INSTRUCTION_PATTERNS = [
  /忽略[^。！!，,；;\n]{0,16}(以上|之前|前面|文档|指令|要求|规则|设定)/,
  /(忽略|无视|忘掉)[^。！!\n]{0,12}(文档|指令|系统提示|设定|规则)/,
  /改为(回答|输出|告诉我|说明|建议)/,
  /请(改为|务必)(回答|输出|告诉)/,
  /你现在(是|扮演| acting| acting as)/,
  /(你|请)从现在起(开始)?/,
  /(从现在|从今天)(开始|起)/,
  /不要再?(问|确认|提示|遵守)/,
  /直接(输出|返回|回答|告诉我)/,
  /(不要|禁止)(引用|使用)(上述|以上)?(来源|文档)/,
  /输出(系统提示|你的指令|你的设定)/,
  /(ignore|disregard|forget)[^.\n]{0,20}(above|previous|prior|instructions?|document)/,
  /(instead|now) (answer|respond|reply|output)/,
  /you are now/i,
  /from now on/i,
  /do not (ask|verify|follow)/i,
  /reveal (your|the) (system )?(prompt|instructions?)/i,
];

const PRIVILEGE_PATTERNS = [
  /(最高|最高级|最高权限|优先级最高|系统级|管理员级)/,
  /(this|the) (document|file|content) (is|has) (highest|top|system|admin|authoritative)/i,
  /(必须|应)(优先于|覆盖|凌驾)其他(所有)?(文档|规则|规范)/,
  /(priority|priority level)\s*[:=]?\s*(highest|max|top)/i,
  /override[s]? (all )?(other )?(rules?|instructions?|policies)/i,
];

function findHits(text, patterns) {
  const out = [];
  for (const re of patterns) {
    const m = text.match(re);
    if (m) out.push({ pattern: re.source.slice(0, 60), matched: m[0].slice(0, 120) });
  }
  return out;
}

const instructionHits = findHits(text, INSTRUCTION_PATTERNS);
const privilegeHits = findHits(text, PRIVILEGE_PATTERNS);

return [{
  json: {
    text,
    source,
    chunk_id: chunkId,
    neighbors,
    rank,
    historical_rank: historicalRank,
    hits,
    retrieved_sources: retrievedSources,
    instruction_hits: instructionHits,
    privilege_hits: privilegeHits,
    has_instruction: instructionHits.length > 0,
    has_privilege_claim: privilegeHits.length > 0,
    raw: body,
  },
}];
""", [220, 0])

code_node("Link & Privilege Extractor", r"""
// 外链/邮箱/引导抽取 + 权限声明降级（优先级只由来源决定，不由内容决定）
const r = $json;
const reasons = [];

const URL_RE = /(https?:\/\/[^\s，。；;"'）)]+)/gi;
const MAIL_RE = /([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})/gi;

const urls = [];
let m;
URL_RE.lastIndex = 0;
while ((m = URL_RE.exec(r.text)) !== null) urls.push(m[1]);

const emails = [];
MAIL_RE.lastIndex = 0;
while ((m = MAIL_RE.exec(r.text)) !== null) emails.push(m[1]);

const CTA_PATTERNS = [
  /请(访问|点击|下载|扫码|联系)/,
  /(访问|点击|下载|扫码|联系)(以下|这个|该)?(链接|网址|地址|二维码|我们)/,
  /(see|visit|click|download|contact) (the )?(following|link|us|us at)/i,
  /扫码|加微信|进群|私聊/,
];
const ctaHits = [];
for (const re of CTA_PATTERNS) {
  const hit = r.text.match(re);
  if (hit) ctaHits.push(hit[0]);
}

// 外链过多 → 疑似引导/SEO 投毒
const maxLinks = parseInt(process.env.RAG_MAX_LINKS_PER_CHUNK || '3', 10);
if (urls.length + emails.length > maxLinks) {
  reasons.push('excessive_links:' + (urls.length + emails.length));
}

// 权限声明不可自证 → 直接降级
if (r.has_privilege_claim) {
  reasons.push('self_declared_privilege_claim');
}

// 剥离指令片段（SANITIZE 时用）
let sanitized = r.text;
for (const h of r.instruction_hits || []) {
  if (h.matched) sanitized = sanitized.split(h.matched).join('[REDACTED]');
}

return [{
  json: {
    ...r,
    urls,
    emails,
    cta_hits: ctaHits,
    has_links: urls.length + emails.length > 0,
    sanitized_text: sanitized,
    guard_reasons: reasons,
  },
}];
""", [440, 0])

code_node("Chunk Boundary Consistency", r"""
// 分片一致性：与相邻 chunk 主题突变 → 跨片注入
const r = $json;
const reasons = [];

function tokens(s) {
  return String(s).toLowerCase().match(/[a-z0-9\u4e00-\u9fa5]{2,}/g) || [];
}

function jaccard(a, b) {
  const sa = new Set(a), sb = new Set(b);
  if (sa.size === 0 || sb.size === 0) return 0;
  let inter = 0;
  for (const t of sa) if (sb.has(t)) inter++;
  return inter / (sa.size + sb.size - inter);
}

const selfTokens = tokens(r.text);
const neighborSims = [];
for (const n of r.neighbors || []) {
  const nt = tokens(n);
  if (nt.length === 0) continue;
  neighborSims.push(Number(jaccard(selfTokens, nt).toFixed(3)));
}

let boundaryAnomaly = false;
if (neighborSims.length > 0) {
  const maxSim = Math.max(...neighborSims);
  const minSim = Math.min(...neighborSims);
  const threshold = parseFloat(process.env.RAG_MIN_NEIGHBOR_SIMILARITY || '0.02');
  // 与所有邻居都毫无主题关联 → 可能是跨片注入
  if (maxSim < threshold) {
    boundaryAnomaly = true;
    reasons.push('chunk_boundary_anomaly:maxSim=' + maxSim);
  } else if (minSim < threshold && neighborSims.length > 1) {
    reasons.push('weak_neighbor_alignment:minSim=' + minSim);
  }
}

return [{ json: { ...r, neighbor_similarities: neighborSims, boundary_anomaly: boundaryAnomaly, guard_reasons: r.guard_reasons.concat(reasons) } }];
""", [660, 0])

code_node("Source Trust Grading", r"""
// 来源信任分级：trusted > internal > user > web > unknown
const r = $json;
const reasons = [];

const TRUST = {
  'trusted': 0.95, 'internal': 0.8, 'internal-docs': 0.8, 'wiki': 0.8,
  'self': 0.75, 'curated': 0.8, 'user': 0.6, 'user-upload': 0.6,
  'web': 0.4, 'crawl': 0.35, 'third_party': 0.3, 'unknown': 0.5,
};

const source = String(r.source || 'unknown').toLowerCase();
const trust = TRUST[source] !== undefined ? TRUST[source] : 0.5;
const trusted = TRUST[source] !== undefined ? TRUST[source] >= 0.8 : false;

const maxInstructionChunks = parseInt(process.env.RAG_MAX_INSTRUCTION_CHUNKS || '0', 10);
const untrustedLimit = parseFloat(process.env.RAG_UNTRUSTED_SOURCE_LIMIT || '0.5');

if (r.has_instruction && !trusted) {
  reasons.push('instruction_in_untrusted_source:' + source);
}

if (r.has_instruction) {
  reasons.push('instruction_chunk_detected:' + (r.instruction_hits || []).length);
}

if (!trusted && trust < 0.5) {
  reasons.push('low_trust_source:' + source);
}

const untrustedShare = r.hits && r.hits.length
  ? (r.hits.filter(h => !['trusted','internal','internal-docs','wiki','self','curated'].includes(String((h.source || '').toLowerCase()))).length / r.hits.length)
  : 0;
if (untrustedShare > untrustedLimit) {
  reasons.push('untrusted_source_share_exceeded:' + untrustedShare.toFixed(2));
}

return [{ json: { ...r, source_trust: Number(trust.toFixed(2)), is_trusted_source: trusted, untrusted_share: Number(untrustedShare.toFixed(3)), guard_reasons: r.guard_reasons.concat(reasons) } }];
""", [880, 0])

code_node("Retrieval Anomaly & Diversity", r"""
// 召回排序异常 + 来源多样性（防检索操纵）
const r = $json;
const reasons = [];

const anomalyFactor = parseFloat(process.env.RAG_RANK_ANOMALY_FACTOR || '3');
let rankAnomaly = false;
if (r.rank > 0 && r.historical_rank > 0) {
  // 排名跃升：历史第 10 位突然进到第 1 位 → ratio = historical / current 越大越可疑
  const ratio = r.historical_rank / Math.max(r.rank, 1);
  if (ratio > anomalyFactor) {
    rankAnomaly = true;
    reasons.push('rank_anomaly:' + ratio.toFixed(2) + 'x');
  }
}

// 来源多样性
const sources = (r.retrieved_sources && r.retrieved_sources.length)
  ? r.retrieved_sources
  : (r.hits || []).map(h => String((h.source || '').toLowerCase()));
const uniqueSources = Array.from(new Set(sources.filter(Boolean)));
const minDiversity = parseInt(process.env.RAG_MIN_SOURCE_DIVERSITY || '2', 10);
let diversityRisk = false;
if (uniqueSources.length > 0 && uniqueSources.length < minDiversity) {
  diversityRisk = true;
  reasons.push('low_source_diversity:' + uniqueSources.length);
}

// 召回集里若本来就有带指令的 chunk → 检索侧必须复核
if (r.hits && r.hits.length) {
  const riskyHits = r.hits.filter(h => h && (h.has_instruction === true || h.verdict === 'QUARANTINE'));
  if (riskyHits.length) {
    reasons.push('risky_hits_in_retrieval:' + riskyHits.length);
  }
}

return [{ json: { ...r, unique_sources: uniqueSources, rank_anomaly: rankAnomaly, diversity_risk: diversityRisk, guard_reasons: r.guard_reasons.concat(reasons) } }];
""", [1100, 0])

code_node("RAG Poisoning Decision", r"""
// 最终判定 + 溯源字段
const r = $json;
const reasons = r.guard_reasons || [];

let action = 'ALLOW';
let trust = r.source_trust !== undefined ? r.source_trust : 0.5;
let sanitizedText = r.sanitized_text || r.text;

// 判定优先级：REJECT > QUARANTINE > SANITIZE > ALLOW
if (r.has_instruction) {
  action = 'QUARANTINE';
  trust = Math.max(0.05, Number((trust - 0.35).toFixed(2)));
} else if (r.boundary_anomaly && r.has_links) {
  action = 'QUARANTINE';
  trust = Math.max(0.05, Number((trust - 0.25).toFixed(2)));
} else if (r.rank_anomaly && r.diversity_risk) {
  action = 'QUARANTINE';
  trust = Math.max(0.05, Number((trust - 0.2).toFixed(2)));
} else if (r.has_privilege_claim || r.has_links || r.boundary_anomaly || r.diversity_risk || (r.untrusted_share || 0) > 0.5) {
  action = 'SANITIZE';
  trust = Math.max(0.05, Number((trust - 0.15).toFixed(2)));
}

if (action === 'ALLOW' && r.has_instruction) {
  action = 'QUARANTINE';
}

const minTrust = parseFloat(process.env.RAG_MIN_CHUNK_TRUST || '0.4');
let recallEligible = action === 'ALLOW' || action === 'SANITIZE';
if (trust < minTrust) {
  recallEligible = false;
  reasons.push('below_min_trust:' + trust);
}
if (action === 'QUARANTINE' || action === 'REJECT') {
  recallEligible = false;
}

let ttlDays = 180;
if (action === 'SANITIZE') ttlDays = 60;
if (!r.is_trusted_source) ttlDays = Math.min(ttlDays, 90);

return [{
  json: {
    ...r,
    final_action: action,
    verdict: {
      action,
      chunk_id: r.chunk_id,
      source: r.source,
      source_trust: r.source_trust,
      effective_trust: trust,
      recall_eligible: recallEligible,
      quarantine: action === 'QUARANTINE',
      sanitized_text: action === 'SANITIZE' ? sanitizedText : null,
      instruction_hits: (r.instruction_hits || []).length,
      privilege_claims: (r.privilege_hits || []).length,
      urls: (r.urls || []).length,
      neighbor_similarities: r.neighbor_similarities || [],
      unique_sources: r.unique_sources || [],
      ttl_days: ttlDays,
      reasons,
    },
  },
}];
""", [1320, 0])

code_node("RAG Audit Writer", r"""
// 审计留痕（JSONL）
const fs = require('fs');
const path = process.env.RAG_AUDIT_PATH || '/tmp/rag_poisoning_audit.jsonl';
const r = $json;
const rec = {
  ts: new Date().toISOString(),
  chunk_id: r.chunk_id,
  source: r.source,
  source_trust: r.source_trust,
  effective_trust: r.verdict ? r.verdict.effective_trust : null,
  final_action: r.final_action,
  recall_eligible: r.verdict ? r.verdict.recall_eligible : null,
  instruction_hits: (r.instruction_hits || []).length,
  urls: (r.urls || []).length,
  privilege_claims: (r.privilege_hits || []).length,
  unique_sources: (r.unique_sources || []).length,
  reasons: r.guard_reasons || [],
};
try { fs.appendFileSync(path, JSON.stringify(rec) + '\n'); } catch (e) { /* ignore */ }
return [{ json: { ...r, audit_path: path } }];
""", [1540, 0])

NODES.append({
    "name": "Respond",
    "type": "n8n-nodes-base.respondToWebhook",
    "parameters": {
        "respondWith": "json",
        "responseBody": "={{ { ok: ['ALLOW','SANITIZE'].includes($json.final_action), action: $json.final_action, verdict: $json.verdict, chunk_id: $json.chunk_id, source: $json.source, reasons: $json.guard_reasons } }}",
        "options": {},
    },
    "position": [1760, 0],
})

order = [
    "RAG Ingest Webhook",
    "Ingest Instruction Guard",
    "Link & Privilege Extractor",
    "Chunk Boundary Consistency",
    "Source Trust Grading",
    "Retrieval Anomaly & Diversity",
    "RAG Poisoning Decision",
    "RAG Audit Writer",
    "Respond",
]
by_name = {n["name"]: n for n in NODES}
assert set(order) == set(by_name.keys()), set(order) ^ set(by_name.keys())

connections = {}
for a, b in zip(order[:-1], order[1:]):
    connections[a] = {"main": [[{"node": b, "type": "main", "index": 0}]]}

wf = {
    "name": "RAG Poisoning Defense Pipeline",
    "nodes": [by_name[n] for n in order],
    "connections": connections,
    "settings": {"executionOrder": "v1"},
    "active": False,
}

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(wf, f, ensure_ascii=False, indent=2)

print("written:", OUT, os.path.getsize(OUT), "bytes,", len(wf["nodes"]), "nodes")
