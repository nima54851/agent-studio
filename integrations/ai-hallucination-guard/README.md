# AI Hallucination Guard

n8n 集成版：在答案返回给用户之前，逐条核验事实主张、校验引用真实性，证据不足时降级为"无法确认"而不是补一个像样的答案。

## 能力

- 主张拆解与检索接地（每条主张绑定 source_id）
- 数值 / 日期 / 相对时间核验
- 引用真实性校验（伪造引用直接拦截）
- 四档置信度分级：SUPPORTED / PARTIAL / UNSUPPORTED / CONTRADICTED
- 硬限阻断 + 拒答降级
- 全链路审计留痕

## 快速开始

```bash
# 导入工作流
curl -X POST http://localhost:5678/rest/workflows \
  -H "Content-Type: application/json" \
  --data @n8n-hallucination-guard.json
```

触发方式：

```bash
curl -X POST http://localhost:5678/webhook/hallucination-check \
  -H "Content-Type: application/json" \
  -d '{
    "answer": "该产品 2024 年营收增长了 30%，据 Smith (2021) 研究显示市场前景广阔。",
    "sources": [
      {"source_id": "s1", "text": "该产品 2024 年营收增长了 23%。"}
    ],
    "citations": ["smith2021"]
  }'
```

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `HALLUCINATION_NUM_TOLERANCE` | 0.05 | 硬限：数值容差（比例），超过判 CONTRADICTED |
| `HALLUCINATION_MAX_UNSOURCED` | 3 | 硬限：无来源主张数，超过则阻断输出 |
| `HALLUCINATION_MAX_FAKE_CITES` | 1 | 硬限：伪造引用数，超过则阻断 |
| `HALLUCINATION_UNVERIFIED_RATIO` | 0.5 | 硬限：未核验主张占比，超过则阻断 |
| `HALLUCINATION_AUDIT_PATH` | `/tmp/hallucination_audit.jsonl` | 审计日志路径 |

## 与其他技能的配合

```
ai-search-engine-automation  →  提供来源集合
        ↓
ai-hallucination-guard      →  核验 + 引用校验 + 拒答
        ↓
ai-prompt-injection-defense →  输出侧安全检测
```

## 版本

- v1.0.0
