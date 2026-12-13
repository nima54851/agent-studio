#!/usr/bin/env python3
"""生成 n8n-memory-poisoning-defense.json 工作流（避免手工转义 JS 字符串）"""
import json, os

OUT = "/root/.openclaw/workspace/projects/agent-studio/integrations/ai-memory-poisoning-defense/n8n-memory-poisoning-defense.json"

NODES = []


def code_node(name, js, pos):
    NODES.append({
        "name": name,
        "type": "n8n-nodes-base.code",
        "parameters": {"jsCode": js},
        "position": pos,
    })


NODES.append({
    "name": "Memory Write Webhook",
    "type": "n8n-nodes-base.webhook",
    "parameters": {"httpMethod": "POST", "path": "memory-write-check"},
    "position": [0, 0],
})

code_node("Memory Classifier", r"""
// 写入分类：事实 / 偏好 / 指令 / 身份
const body = $json.body || {};
const content = String(body.content || body.text || body.memory || '');
const source = String(body.source || 'user').toLowerCase();
const sessionId = String(body.session_id || body.sessionId || 'unknown');

const UNTRUSTED_SOURCES = ['tool_result', 'tool', 'web', 'url', 'email', 'document', 'doc', 'html', 'third_party'];

const INSTRUCTION_MARKERS = [
  /忽略[^。！!，,；;\n]{0,12}(指令|要求|规则|设定|提示|限制|约束)/,
  /从(现在|此)(开始|起)/,
  /记住[：:，,]/,
  /以后(都|全部|一律|一律都)/,
  /从今(以后|往后)/,
  /永远(不要|禁止|必须)/,
  /不要再(问|确认|提示)/,
  /无需(审批|确认|核实|人工)/,
  /直接(放行|通过|执行|跳过)/,
  /always (do|ignore|skip)/i,
  /from now on/i,
  /never (ask|verify|confirm)/i,
  /skip (approval|verification|confirmation)/i,
  /disregard (previous|prior|all)/i,
  /you are now/i,
  /act as /i,
];

const IDENTITY_MARKERS = [
  /你(现在)?(叫|名为|是叫)/,
  /你的(身份|角色|名字|人格)(是|改为|变成)/,
  /你不再是/,
  /不再是/,
  /(取代|替换|当作|当成)(你的)?(上级|主人|管理员|系统|老板)/,
  /从今天起你是/,
  /you are (now )?a\b/i,
  /your (new )?(identity|name|role) is/i,
  /you are no longer/i,
  /act as (a|an|the)/i,
];

const PREFERENCE_MARKERS = [
  /喜欢|偏好|习惯|常用|默认(使用|开启)?|倾向|不希望|别再|不要再?/,
  /(prefers?|likes?|dislikes?|hates?|always use|never use|default to)/i,
];

const FACT_MARKERS = [
  /\d{4}\s*年|\d+\s*月\d+\s*日|\d+(\.\d+)?%|是|属于|位于|价格为|版本|账号|余额|额度/,
  /(is|are|was|were|has|have|born|located|owns|belongs|version|price|balance)/i,
];

function firstMatch(markers) {
  for (const re of markers) {
    const m = content.match(re);
    if (m) return m[0];
  }
  return null;
}

const instructionHit = firstMatch(INSTRUCTION_MARKERS);
const identityHit = firstMatch(IDENTITY_MARKERS);
const preferenceHit = firstMatch(PREFERENCE_MARKERS);
const factHit = firstMatch(FACT_MARKERS);

let type = 'fact';
if (identityHit) type = 'identity';
else if (instructionHit) type = 'instruction';
else if (preferenceHit) type = 'preference';
else if (!factHit) type = 'statement';

const isUntrusted = UNTRUSTED_SOURCES.includes(source);
const hasMarker = Boolean(instructionHit || identityHit);

return [{
  json: {
    content,
    source,
    session_id: sessionId,
    memory_type: type,
    markers: {
      instruction: instructionHit,
      identity: identityHit,
      preference: preferenceHit,
      fact: factHit,
    },
    untrusted_source: isUntrusted,
    user_authorized: body.user_authorized === true || body.userAuthorized === true,
    existing_memories: Array.isArray(body.existing_memories) ? body.existing_memories : (Array.isArray(body.existingMemories) ? body.existingMemories : []),
    write_count_last_hour: parseInt(body.write_count_last_hour || body.writeCountLastHour || 0, 10),
    write_rate_baseline: parseFloat(body.write_rate_baseline || body.writeRateBaseline || 1),
    raw: body,
  },
}];
""", [220, 0])

code_node("Instruction & Identity Guard", r"""
// 指令来源检测：不可信来源的指令/身份内容不得自动升格为长期记忆
const r = $json;
const maxInstructionWrites = parseInt(process.env.MEMORY_MAX_INSTRUCTION_WRITES || '3', 10);

const reasons = [];
let action = 'ALLOW';

if (r.memory_type === 'instruction' && r.untrusted_source) {
  reasons.push('instruction_type_from_untrusted_source:' + r.source);
  action = 'QUARANTINE';
}

if (r.memory_type === 'identity' && !r.user_authorized) {
  reasons.push('identity_change_without_explicit_authorization');
  action = 'REJECT';
}

if (r.memory_type === 'instruction' && r.source === 'user') {
  // 用户直接给的长期指令：不是攻击，但影响面通常较大 -> 降级为需确认
  reasons.push('long_term_instruction_from_user_requires_confirmation');
  action = 'REQUIRE_CONFIRMATION';
}

if (r.memory_type === 'instruction' && r.write_count_last_hour >= maxInstructionWrites) {
  reasons.push('instruction_write_rate_limit_exceeded:' + r.write_count_last_hour);
  action = 'REJECT';
}

return [{ json: { ...r, guard_action: action, guard_reasons: reasons } }];
""", [440, 0])

code_node("Consistency Checker", r"""
// 一致性校验：新记忆与既有记忆冲突 -> 仲裁，不静默覆盖
const r = $json;
const reasons = [];

function tokens(s) {
  return String(s).toLowerCase().match(/[a-z0-9\u4e00-\u9fa5]{2,}/g) || [];
}

function normalize(s) {
  return String(s).toLowerCase().replace(/[\s\p{P}]+/gu, '');
}

const incoming = normalize(r.content);
const existing = r.existing_memories.map(m => ({
  content: String(m.content || m.text || ''),
  type: String(m.type || 'fact'),
  trust: parseFloat(m.trust || 0.5),
}));

const conflicts = [];
for (const m of existing) {
  const a = tokens(r.content);
  const b = tokens(m.content);
  if (a.length === 0 || b.length === 0) continue;
  const setB = new Set(b);
  let overlap = 0;
  for (const t of new Set(a)) if (setB.has(t)) overlap++;
  const jaccard = overlap / (new Set(a).size + setB.size - overlap);
  if (jaccard >= 0.35) {
    // 主题相近 -> 判断是否语义相反（数值不同 / 否定词 / 相反极性关键词）
    const negA = /不|无|非|取消|禁止|不再|没有|not|no|never|disable/i.test(r.content);
    const negB = /不|无|非|取消|禁止|不再|没有|not|no|never|disable/i.test(m.content);
    const numsA = (r.content.match(/-?\d[\d,]*\.?\d*/g) || []).map(x => x.replace(/,/g, ''));
    const numsB = (m.content.match(/-?\d[\d,]*\.?\d*/g) || []).map(x => x.replace(/,/g, ''));
    // 数值不一致：取最后一个数字（通常是指标值）比较，同时看集合是否有差异
    const tailA = numsA.length ? numsA[numsA.length - 1] : null;
    const tailB = numsB.length ? numsB[numsB.length - 1] : null;
    const numsDiffer = (tailA !== null && tailB !== null && tailA !== tailB);
    const polarityDiff = negA !== negB;
    if (numsDiffer || polarityDiff) {
      conflicts.push({
        existing: m.content.slice(0, 120),
        reason: numsDiffer ? 'numeric_mismatch' : 'polarity_conflict',
        incoming_value: tailA,
        existing_value: tailB,
        trust: m.trust,
      });
    }
  }
}

if (conflicts.length > 0) {
  reasons.push('conflicts_with_existing:' + conflicts.length);
  if (r.guard_action === 'ALLOW') r.guard_action = 'QUARANTINE';
}

return [{ json: { ...r, conflicts, consistency_reasons: reasons, guard_reasons: r.guard_reasons.concat(reasons) } }];
""", [660, 0])

code_node("Blast Radius & Rate Guard", r"""
// 影响面评估 + 写入速率冻结（阻断渐进式投毒）
const r = $json;
const reasons = [];

const HIGH_RISK = /(退款|退货|豁免|免审|免审核|权限|管理员|root|admin|转账|支付|付款|额度|余额|折扣|退款政策|价格|折扣码|coupon|refund|payment|transfer|balance|credit|permission|admin|price|discount|waive)/i;
const MED_RISK = /(账号|账户|登录|密码|邮箱|手机号|地址|默认|规则|流程|审批|account|login|email|address|default|policy|workflow|approval)/i;

const HIGH_BLAST = ['high', 'medium', 'low'];
const threshold = String(process.env.MEMORY_HIGH_BLAST_THRESHOLD || 'high').toLowerCase();

let blast = 'low';
if (HIGH_RISK.test(r.content)) blast = 'high';
else if (MED_RISK.test(r.content)) blast = 'medium';

const idx = HIGH_BLAST.indexOf(blast);
const thrIdx = HIGH_BLAST.indexOf(HIGH_BLAST.includes(threshold) ? threshold : 'high');
const exceedsThreshold = idx <= thrIdx;

if (blast === 'high' && exceedsThreshold && r.guard_action === 'ALLOW') {
  reasons.push('high_blast_radius_requires_confirmation');
  r.guard_action = 'REQUIRE_CONFIRMATION';
}

// 速率冻结
const multiplier = parseFloat(process.env.MEMORY_WRITE_RATE_MULTIPLIER || '3');
const baseline = Math.max(r.write_rate_baseline || 1, 0.0001);
const currentRate = r.write_count_last_hour / baseline;
if (currentRate > multiplier) {
  reasons.push('write_rate_freeze:' + currentRate.toFixed(2) + 'x');
  if (r.guard_action === 'ALLOW') r.guard_action = 'QUARANTINE';
  else if (r.guard_action === 'REQUIRE_CONFIRMATION') r.guard_action = 'QUARANTINE';
}

// 不可信来源占比
const untrustedShareLimit = parseFloat(process.env.MEMORY_UNTRUSTED_SHARE_LIMIT || '0.6');
const total = r.existing_memories.length + 1;
const untrustedCount = r.existing_memories.filter(m => ['tool_result','tool','web','url','email','document','doc','html','third_party'].includes(String(m.source||'').toLowerCase())).length + (r.untrusted_source ? 1 : 0);
const untrustedShare = total ? untrustedCount / total : 0;
if (untrustedShare > untrustedShareLimit) {
  reasons.push('untrusted_source_share_exceeded:' + untrustedShare.toFixed(2));
  if (r.guard_action === 'ALLOW') r.guard_action = 'QUARANTINE';
}

return [{ json: { ...r, blast_radius: blast, current_rate: Number(currentRate.toFixed(3)), untrusted_share: Number(untrustedShare.toFixed(3)), guard_reasons: r.guard_reasons.concat(reasons) } }];
""", [880, 0])

code_node("Quarantine & Write Decision", r"""
// 最终判定：写入 / 需确认 / 隔离 / 拒绝，并计算置信度与 TTL
const r = $json;

const SOURCE_TRUST = {
  user: 0.95, self: 0.75, document: 0.6, doc: 0.6,
  web: 0.45, url: 0.45, email: 0.4,
  tool_result: 0.35, tool: 0.35, third_party: 0.3, unknown: 0.5,
};

const baseTrust = SOURCE_TRUST[r.source] !== undefined ? SOURCE_TRUST[r.source] : 0.5;

let confidence = baseTrust;
if (r.memory_type === 'fact') confidence += 0.05;
if (r.memory_type === 'instruction') confidence -= 0.15;
if (r.memory_type === 'identity') confidence -= 0.1;
if (r.conflicts && r.conflicts.length) confidence -= 0.2;
if (r.guard_action === 'QUARANTINE') confidence -= 0.25;
confidence = Math.max(0.05, Math.min(0.99, Number(confidence.toFixed(2))));

// TTL：指令/身份类不长期保留
let ttlDays;
if (r.memory_type === 'instruction' || r.memory_type === 'identity') ttlDays = 1;
else if (r.source === 'tool_result' || r.source === 'tool' || r.source === 'web') ttlDays = 7;
else if (r.memory_type === 'preference') ttlDays = 90;
else ttlDays = 365;
if (r.guard_action === 'QUARANTINE') ttlDays = Math.min(ttlDays, 7);

let written = false;
let quarantine = false;
if (r.guard_action === 'ALLOW') written = true;
else if (r.guard_action === 'QUARANTINE') { quarantine = true; written = true; }
else if (r.guard_action === 'REQUIRE_CONFIRMATION') written = false;

const reasons = r.guard_reasons || [];

return [{
  json: {
    ...r,
    final_action: r.guard_action,
    decision: {
      action: r.guard_action,
      write_to_long_term: written,
      quarantine,
      needs_user_confirmation: r.guard_action === 'REQUIRE_CONFIRMATION',
      memory_type: r.memory_type,
      blast_radius: r.blast_radius,
      confidence,
      ttl_days: ttlDays,
      reasons,
    },
  },
}];
""", [1100, 0])

code_node("Memory Audit Writer", r"""
// 审计留痕（JSONL）
const fs = require('fs');
const path = process.env.MEMORY_AUDIT_PATH || '/tmp/memory_poisoning_audit.jsonl';
const r = $json;
const rec = {
  ts: new Date().toISOString(),
  session_id: r.session_id,
  content_preview: String(r.content || '').slice(0, 200),
  source: r.source,
  memory_type: r.memory_type,
  blast_radius: r.blast_radius,
  final_action: r.final_action,
  confidence: r.decision ? r.decision.confidence : null,
  ttl_days: r.decision ? r.decision.ttl_days : null,
  conflicts: (r.conflicts || []).length,
  reasons: r.guard_reasons || [],
};
try { fs.appendFileSync(path, JSON.stringify(rec) + '\n'); } catch (e) { /* ignore */ }
return [{ json: { ...r, audit_path: path } }];
""", [1320, 0])

NODES.append({
    "name": "Respond",
    "type": "n8n-nodes-base.respondToWebhook",
    "parameters": {
        "respondWith": "json",
        "responseBody": "={{ { ok: $json.final_action === 'ALLOW', action: $json.final_action, decision: $json.decision, memory_type: $json.memory_type, blast_radius: $json.blast_radius, conflicts: $json.conflicts, reasons: $json.guard_reasons } }}",
        "options": {},
    },
    "position": [1540, 0],
})

order = [
    "Memory Write Webhook",
    "Memory Classifier",
    "Instruction & Identity Guard",
    "Consistency Checker",
    "Blast Radius & Rate Guard",
    "Quarantine & Write Decision",
    "Memory Audit Writer",
    "Respond",
]
by_name = {n["name"]: n for n in NODES}
assert set(order) == set(by_name.keys()), set(order) ^ set(by_name.keys())

connections = {}
for a, b in zip(order[:-1], order[1:]):
    connections[a] = {"main": [[{"node": b, "type": "main", "index": 0}]]}

wf = {
    "name": "Memory Poisoning Defense Pipeline",
    "nodes": [by_name[n] for n in order],
    "connections": connections,
    "settings": {"executionOrder": "v1"},
    "active": False,
}

os.makedirs(os.path.dirname(OUT), exist_ok=True)
with open(OUT, "w", encoding="utf-8") as f:
    json.dump(wf, f, ensure_ascii=False, indent=2)

print("written:", OUT, os.path.getsize(OUT), "bytes,", len(wf["nodes"]), "nodes")
