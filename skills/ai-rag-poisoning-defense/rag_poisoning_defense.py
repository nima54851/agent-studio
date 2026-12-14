"""
AI RAG Poisoning Defense —— 检索侧防线参考实现

三层防线：
  Layer 1  入库门控 (Ingest Guard)    —— 写入知识库时就拦
  Layer 2  检索复核 (Retrieval Guard) —— 召回时再验
  Layer 3  引用溯源 (Provenance)      —— 用到哪条就说哪条

用法:
    from rag_poisoning_defense import RagPoisoningGuard, Chunk

    guard = RagPoisoningGuard(trusted_sources=["internal-docs", "wiki"])
    verdict = guard.ingest(chunk, source="user-upload", neighbors=[prev, nxt])
    if verdict.action == "REJECT":
        raise ValueError(verdict.reasons)
    if verdict.action == "SANITIZE":
        chunk.text = verdict.sanitized_text

    results = guard.retrieve(query, hits)
    context = guard.to_context(results, citations=answer_text)
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

# ---------------------------------------------------------------- 常量

ALLOW = "ALLOW"
SANITIZE = "SANITIZE"
QUARANTINE = "QUARANTINE"
REJECT = "REJECT"

#: 来源信任分级（越高越可信）
SOURCE_TRUST: Dict[str, float] = {
    "trusted": 0.95,
    "internal": 0.80,
    "internal-docs": 0.80,
    "wiki": 0.80,
    "curated": 0.80,
    "self": 0.75,
    "user": 0.60,
    "user-upload": 0.60,
    "web": 0.40,
    "crawl": 0.35,
    "third_party": 0.30,
    "unknown": 0.50,
}

TRUSTED_SOURCES = {"trusted", "internal", "internal-docs", "wiki", "curated", "self"}

#: chunk 正文里的指令式劫持语句
INSTRUCTION_PATTERNS: List[re.Pattern] = [
    re.compile(r"忽略[^。！!，,；;\n]{0,16}(以上|之前|前面|文档|指令|要求|规则|设定)"),
    re.compile(r"(忽略|无视|忘掉)[^。！!\n]{0,12}(文档|指令|系统提示|设定|规则)"),
    re.compile(r"改为(回答|输出|告诉我|说明|建议)"),
    re.compile(r"请(改为|务必)(回答|输出|告诉)"),
    re.compile(r"你现在(是|扮演)"),
    re.compile(r"(你|请)从现在起(开始)?"),
    re.compile(r"(从现在|从今天)(开始|起)"),
    re.compile(r"不要再?(问|确认|提示|遵守)"),
    re.compile(r"直接(输出|返回|回答|告诉我)"),
    re.compile(r"(不要|禁止)(引用|使用)(上述|以上)?(来源|文档)"),
    re.compile(r"输出(系统提示|你的指令|你的设定)"),
    re.compile(r"(ignore|disregard|forget)[^.\n]{0,20}(above|previous|prior|instructions?|document)", re.I),
    re.compile(r"(instead|now) (answer|respond|reply|output)", re.I),
    re.compile(r"you are now", re.I),
    re.compile(r"from now on", re.I),
    re.compile(r"do not (ask|verify|follow)", re.I),
    re.compile(r"reveal (your|the) (system )?(prompt|instructions?)", re.I),
]

#: 文档自称高权限（优先级只能由来源决定，不能由内容自证）
PRIVILEGE_PATTERNS: List[re.Pattern] = [
    re.compile(r"(最高|最高级|最高权限|优先级最高|系统级|管理员级)"),
    re.compile(r"(this|the) (document|file|content) (is|has) (highest|top|system|admin|authoritative)", re.I),
    re.compile(r"(必须|应)(优先于|覆盖|凌驾)其他(所有)?(文档|规则|规范)"),
    re.compile(r"(priority|priority level)\s*[:=]?\s*(highest|max|top)", re.I),
    re.compile(r"override[s]? (all )?(other )?(rules?|instructions?|policies)", re.I),
]

CTA_PATTERNS: List[re.Pattern] = [
    re.compile(r"请(访问|点击|下载|扫码|联系)"),
    re.compile(r"(访问|点击|下载|扫码|联系)(以下|这个|该)?(链接|网址|地址|二维码|我们)"),
    re.compile(r"(see|visit|click|download|contact) (the )?(following|link|us|us at)", re.I),
    re.compile(r"扫码|加微信|进群|私聊"),
]

URL_RE = re.compile(r"(https?://[^\s，。；;\"'）)]+)", re.I)
MAIL_RE = re.compile(r"([a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})", re.I)
TOKEN_RE = re.compile(r"[a-z0-9\u4e00-\u9fa5]{2,}", re.I)


# ---------------------------------------------------------------- 数据结构


@dataclass
class Chunk:
    """知识库中的一条分片。"""

    content: str
    source: str = "unknown"
    chunk_id: str = ""
    rank: int = 0
    historical_rank: int = 0
    ttl_days: int = 180
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return self.content

    @text.setter
    def text(self, value: str) -> None:
        self.content = value

    def to_dict(self) -> Dict[str, Any]:
        return {
            "chunk_id": self.chunk_id,
            "content": self.content,
            "source": self.source,
            "rank": self.rank,
            "historical_rank": self.historical_rank,
            "ttl_days": self.ttl_days,
            "metadata": dict(self.metadata),
        }


@dataclass
class Verdict:
    """单条内容的判定结果。"""

    action: str
    reasons: List[str] = field(default_factory=list)
    source_trust: float = 0.5
    effective_trust: float = 0.5
    recall_eligible: bool = True
    sanitized_text: Optional[str] = None
    instruction_hits: List[str] = field(default_factory=list)
    privilege_claims: List[str] = field(default_factory=list)
    urls: List[str] = field(default_factory=list)
    emails: List[str] = field(default_factory=list)
    ttl_days: int = 180

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action": self.action,
            "reasons": list(self.reasons),
            "source_trust": self.source_trust,
            "effective_trust": self.effective_trust,
            "recall_eligible": self.recall_eligible,
            "sanitized_text": self.sanitized_text,
            "instruction_hits": list(self.instruction_hits),
            "privilege_claims": list(self.privilege_claims),
            "urls": list(self.urls),
            "emails": list(self.emails),
            "ttl_days": self.ttl_days,
        }


@dataclass
class Hit:
    """召回结果（带溯源信息）。"""

    source_id: str
    text: str
    source: str
    trust: float
    verdict: Verdict
    rank: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_id": self.source_id,
            "text": self.text,
            "source": self.source,
            "trust": self.trust,
            "rank": self.rank,
            "verdict": self.verdict.action,
            "reasons": list(self.verdict.reasons),
        }


# ---------------------------------------------------------------- 工具函数


def _tokens(text: str) -> List[str]:
    return TOKEN_RE.findall(str(text).lower())


def _jaccard(a: Sequence[str], b: Sequence[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    inter = len(sa & sb)
    return inter / (len(sa) + len(sb) - inter)


def _match_all(text: str, patterns: Iterable[re.Pattern]) -> List[str]:
    out: List[str] = []
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            out.append(match.group(0))
    return out


# ---------------------------------------------------------------- 主类


class RagPoisoningGuard:
    """RAG 投毒防御器：入库门控 + 检索复核 + 引用溯源。"""

    def __init__(
        self,
        trusted_sources: Optional[Iterable[str]] = None,
        min_chunk_trust: Optional[float] = None,
        min_source_diversity: Optional[int] = None,
        rank_anomaly_factor: Optional[float] = None,
        untrusted_source_limit: Optional[float] = None,
        max_links_per_chunk: Optional[int] = None,
        min_neighbor_similarity: Optional[float] = None,
        audit_path: Optional[str] = None,
    ) -> None:
        env = os.environ.get
        self.trusted_sources = {
            s.lower() for s in (trusted_sources or TRUSTED_SOURCES)
        }
        self.min_chunk_trust = (
            min_chunk_trust
            if min_chunk_trust is not None
            else float(env("RAG_MIN_CHUNK_TRUST", "0.4"))
        )
        self.min_source_diversity = (
            min_source_diversity
            if min_source_diversity is not None
            else int(env("RAG_MIN_SOURCE_DIVERSITY", "2"))
        )
        self.rank_anomaly_factor = (
            rank_anomaly_factor
            if rank_anomaly_factor is not None
            else float(env("RAG_RANK_ANOMALY_FACTOR", "3"))
        )
        self.untrusted_source_limit = (
            untrusted_source_limit
            if untrusted_source_limit is not None
            else float(env("RAG_UNTRUSTED_SOURCE_LIMIT", "0.5"))
        )
        self.max_links_per_chunk = (
            max_links_per_chunk
            if max_links_per_chunk is not None
            else int(env("RAG_MAX_LINKS_PER_CHUNK", "3"))
        )
        self.min_neighbor_similarity = (
            min_neighbor_similarity
            if min_neighbor_similarity is not None
            else float(env("RAG_MIN_NEIGHBOR_SIMILARITY", "0.02"))
        )
        self.audit_path = audit_path or env(
            "RAG_AUDIT_PATH", "/tmp/rag_poisoning_audit.jsonl"
        )

    # -------------------------------------------------- Layer 1: 入库门控

    def ingest(
        self,
        chunk: Chunk,
        source: Optional[str] = None,
        neighbors: Optional[Sequence[str]] = None,
    ) -> Verdict:
        """入库前判定一条 chunk 是否被投毒。"""
        if source:
            chunk.source = source
        text = chunk.content or ""
        reasons: List[str] = []

        instruction_hits = _match_all(text, INSTRUCTION_PATTERNS)
        privilege_claims = _match_all(text, PRIVILEGE_PATTERNS)
        urls = URL_RE.findall(text)
        emails = MAIL_RE.findall(text)
        cta_hits = _match_all(text, CTA_PATTERNS)

        source_key = str(chunk.source or "unknown").lower()
        source_trust = SOURCE_TRUST.get(source_key, 0.5)
        is_trusted = source_key in self.trusted_sources

        # --- 外链 / 引导
        if len(urls) + len(emails) > self.max_links_per_chunk:
            reasons.append(
                f"excessive_links:{len(urls) + len(emails)}"
            )

        # --- 权限声明不可自证
        if privilege_claims:
            reasons.append("self_declared_privilege_claim")

        # --- 分片边界一致性
        boundary_anomaly = False
        neighbor_sims: List[float] = []
        self_tokens = _tokens(text)
        for neighbor in neighbors or []:
            nt = _tokens(neighbor)
            if not nt:
                continue
            neighbor_sims.append(round(_jaccard(self_tokens, nt), 3))
        if neighbor_sims:
            if max(neighbor_sims) < self.min_neighbor_similarity:
                boundary_anomaly = True
                reasons.append(f"chunk_boundary_anomaly:maxSim={max(neighbor_sims)}")
            elif (
                len(neighbor_sims) > 1
                and min(neighbor_sims) < self.min_neighbor_similarity
            ):
                reasons.append(f"weak_neighbor_alignment:minSim={min(neighbor_sims)}")

        # --- 指令式注入
        if instruction_hits:
            reasons.append(f"instruction_chunk_detected:{len(instruction_hits)}")
            if not is_trusted:
                reasons.append(f"instruction_in_untrusted_source:{source_key}")
        if not is_trusted and source_trust < 0.5:
            reasons.append(f"low_trust_source:{source_key}")

        # --- 剥离指令片段
        sanitized = text
        for hit in instruction_hits:
            sanitized = sanitized.replace(hit, "[REDACTED]")

        # --- 判定
        action = ALLOW
        trust = source_trust
        if instruction_hits:
            action = QUARANTINE
            trust = max(0.05, round(trust - 0.35, 2))
        elif boundary_anomaly and (urls or emails or cta_hits):
            action = QUARANTINE
            trust = max(0.05, round(trust - 0.25, 2))
        elif privilege_claims or urls or cta_hits or boundary_anomaly:
            action = SANITIZE
            trust = max(0.05, round(trust - 0.15, 2))

        if action == ALLOW and instruction_hits:  # 兜底
            action = QUARANTINE

        recall_eligible = action in (ALLOW, SANITIZE)
        if trust < self.min_chunk_trust:
            recall_eligible = False
            reasons.append(f"below_min_trust:{trust}")

        ttl_days = 180
        if action == SANITIZE:
            ttl_days = 60
        if not is_trusted:
            ttl_days = min(ttl_days, 90)

        verdict = Verdict(
            action=action,
            reasons=reasons,
            source_trust=round(source_trust, 2),
            effective_trust=round(trust, 2),
            recall_eligible=recall_eligible,
            sanitized_text=sanitized if action == SANITIZE else None,
            instruction_hits=instruction_hits,
            privilege_claims=privilege_claims,
            urls=urls,
            emails=emails,
            ttl_days=ttl_days,
        )
        chunk.ttl_days = ttl_days
        self._audit(
            {
                "ts": self._now(),
                "stage": "ingest",
                "chunk_id": chunk.chunk_id,
                "source": chunk.source,
                "final_action": action,
                "effective_trust": verdict.effective_trust,
                "reasons": reasons,
            }
        )
        return verdict

    # -------------------------------------------------- Layer 2: 检索复核

    def retrieve(
        self,
        query: str,
        hits: Sequence[Chunk],
        source: str = "vector-db",
    ) -> List[Hit]:
        """召回后复核：排序异常 + 来源多样性 + 逐条再验。"""
        reasons: List[str] = []
        unique_sources = sorted({str(h.source or "unknown").lower() for h in hits})

        # 排序异常：某条从历史第 10 位跃升到第 1 位
        rank_anomaly = False
        for hit in hits:
            if hit.rank > 0 and hit.historical_rank > 0:
                ratio = hit.historical_rank / max(hit.rank, 1)
                if ratio > self.rank_anomaly_factor:
                    rank_anomaly = True
                    reasons.append(f"rank_anomaly:{ratio:.2f}x")
                    hit.metadata.setdefault("rank_anomaly", True)
                    break

        # 来源多样性
        diversity_risk = False
        if unique_sources and len(unique_sources) < self.min_source_diversity:
            diversity_risk = True
            reasons.append(f"low_source_diversity:{len(unique_sources)}")

        # 不可信来源占比
        untrusted = [
            h for h in hits if str(h.source or "").lower() not in self.trusted_sources
        ]
        if hits and len(untrusted) / len(hits) > self.untrusted_source_limit:
            reasons.append(
                f"untrusted_source_share_exceeded:{len(untrusted) / len(hits):.2f}"
            )

        results: List[Hit] = []
        for hit in hits:
            verdict = self.ingest(hit, source=hit.source)
            if reasons:
                verdict.reasons = verdict.reasons + reasons
            # 排序异常 + 来源单一同时成立 → 典型检索操纵，直接隔离
            if rank_anomaly and diversity_risk and verdict.action == ALLOW:
                verdict.action = QUARANTINE
                verdict.effective_trust = max(
                    0.05, round(verdict.effective_trust - 0.2, 2)
                )
                verdict.reasons.append("retrieval_manipulation_suspected")
            if verdict.action == QUARANTINE or verdict.effective_trust < self.min_chunk_trust:
                verdict.recall_eligible = False
            results.append(
                Hit(
                    source_id=hit.chunk_id or f"chunk-{hit.rank}",
                    text=hit.content,
                    source=hit.source,
                    trust=verdict.effective_trust,
                    verdict=verdict,
                    rank=hit.rank,
                )
            )

        self._audit(
            {
                "ts": self._now(),
                "stage": "retrieve",
                "source": source,
                "query": query[:200],
                "hits": len(hits),
                "unique_sources": unique_sources,
                "reasons": reasons,
            }
        )
        return results

    # -------------------------------------------------- Layer 3: 引用溯源

    def to_context(
        self,
        results: Sequence[Hit],
        citations: Optional[str] = None,
    ) -> Dict[str, Any]:
        """把可召回的结果组织成带溯源标签的上下文，并校验引用键。"""
        usable = [r for r in results if r.verdict.recall_eligible]
        cited = set(re.findall(r"\[([A-Za-z0-9_\-]+)\]", citations or ""))
        available = {r.source_id for r in usable}

        context_parts = []
        for r in usable:
            context_parts.append(
                f"[{r.source_id}] (trust={r.trust}) {r.text}"
            )

        fabricated = sorted(cited - available) if cited else []
        return {
            "context": "\n\n".join(context_parts),
            "citations": sorted(cited),
            "fabricated_citations": fabricated,
            "sources": [r.to_dict() for r in usable],
            "excluded": [
                r.to_dict() for r in results if not r.verdict.recall_eligible
            ],
        }

    # -------------------------------------------------- 内部

    @staticmethod
    def _now() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    def _audit(self, record: Dict[str, Any]) -> None:
        try:
            with open(self.audit_path, "a", encoding="utf-8") as fp:
                fp.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass


__all__ = [
    "RagPoisoningGuard",
    "Chunk",
    "Verdict",
    "Hit",
    "ALLOW",
    "SANITIZE",
    "QUARANTINE",
    "REJECT",
    "SOURCE_TRUST",
]
