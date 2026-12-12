# AI Hallucination Guard Automation

防幻觉技能包 —— 检索接地 → 主张拆解 → 逐条核验 → 引用校验 → 不确定性标注 → 阻断/降级。

## 快速安装

```bash
cp -r skills/ai-hallucination-guard ~/.openclaw/workspace/skills/
cp -r integrations/ai-hallucination-guard ~/.openclaw/workspace/skills/
```

## 能力清单

| 能力 | 说明 |
|---|---|
| Grounding | 每条主张必须绑定 source_id，无来源的自由发挥被拦 |
| Claim Decomposition | 长答案拆成可判定的原子事实单元 |
| Numeric Verification | 数字与来源做容差比对（默认 5%） |
| Date Verification | 日期与相对时间表述单独核验 |
| Citation Check | 引用必须真实存在于来源集合，否则判伪造 |
| Calibration | 证据不足时标注不确定，而非补一个像样的答案 |
| Refusal Generation | 核验失败时生成"无法确认"式降级回答 |
| Audit Trail | 每条主张记录判定依据与命中段落 |

## 典型场景

- RAG 问答：答案里混着检索结果里没有的数字和结论
- 合同/条款问答：模型引用了不存在的条款号或法条
- 竞品/市场报告：具体日期、融资轮次、人名被编造
- 研究综述：引用了不存在的论文，作者年份随意拼
- 客服机器人：承诺了政策里没有的退款条款

## 与 n8n 集成

导入 `n8n-hallucination-guard.json` 即可获得一条完整防幻觉管道：

Webhook 触发 → 主张拆解 → 数值/日期核验 → 引用校验 → 置信度分级 → 门控 → 返回（必要时降级拒答）。

## 版本

- v1.0.0
