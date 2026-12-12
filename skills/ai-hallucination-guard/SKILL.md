# AI Hallucination Guard Automation

> 给模型输出装一道"事实核查 + 引用校验"闸门：不知道就说不知道，编造必须被拦下

## 概述

幻觉（Hallucination）不是模型"笨"，而是**生成目标与事实目标不一致**：模型被训练成"下一个 token 最像什么"，而不是"这句话是否属实"。当任务需要事实、引用、数字、日期时，模型会用**统计上像真的**内容填补空白。

本技能提供一套可落地的防幻觉链路：**检索接地 → 主张拆解 → 逐条核验 → 引用校验 → 不确定性标注 → 阻断/降级**。核心思路是"**输出必须能追溯到输入或权威来源**"，而不是"让模型自己判断自己是不是在编"。

## 与相邻技能的区别

| 技能 | 解决的问题 |
|---|---|
| `ai-prompt-injection-defense` | 输入侧：不可信内容劫持指令 |
| `ai-hallucination-guard`（本技能） | 输出侧：模型编造事实、伪造引用 |
| `ai-safety-guard-automation` | 通用输入输出护栏（内容安全/合规） |
| `ai-agent-eval-harness` | 批量评测框架（跑分、回归） |
| `ai-search-engine-automation` | 检索能力底座（本技能消费其结果） |

## 四类典型幻觉

```
┌──────────────────────────────────────────────────────┐
│ 1. 事实编造 (Fabrication)                             │
│    "张伟在 2019 年创立了 XX 公司" —— 公司不存在     │
├──────────────────────────────────────────────────────┤
│ 2. 引用伪造 (Fake Citation)                           │
│    "据 Smith et al. (2021) 研究" —— 论文不存在     │
├──────────────────────────────────────────────────────┤
│ 3. 数值漂移 (Numeric Drift)                           │
│    检索到 "增长 23%" → 输出 "增长 30%"              │
├──────────────────────────────────────────────────────┤
│ 4. 过度自信 (Overconfidence)                          │
│    证据不足却用肯定语气、具体到虚假的细节           │
└──────────────────────────────────────────────────────┘
```

## 六层防幻觉模型

```
┌─────────────────────────────────────────────────────┐
│ Layer 1  检索接地 (Grounding)                       │  每条主张挂上 source_id
├─────────────────────────────────────────────────────┤
│ Layer 2  主张拆解 (Claim Decomposition)             │  长答案拆成可判定原子主张
├─────────────────────────────────────────────────────┤
│ Layer 3  逐条核验 (Verification)                    │  数字/日期/实体 精确比对
├─────────────────────────────────────────────────────┤
│ Layer 4  引用校验 (Citation Check)                  │  引用是否真实存在于来源中
├─────────────────────────────────────────────────────┤
│ Layer 5  不确定性标注 (Calibration)                  │  证据不足 → 明说不知道
├─────────────────────────────────────────────────────┤
│ Layer 6  阻断/降级 (Gate)                           │  不可核验 → 标记/拒答/转人工
└─────────────────────────────────────────────────────┘
```

## 核心能力

- **检索接地**：回答必须绑定 `source_id`，无来源的自由发挥会被拦截
- **主张拆解**：把段落切成可判定的事实单元（人名、数字、日期、机构、指标）
- **数值核验**：从回答里抽出的数字与来源中的数字做容差比对（默认 5%）
- **日期核验**：日期、时长、"最近三个月"这类相对时间表述单独校验
- **引用校验**：引用文献/URL/条款必须在提供的来源集合里命中，否则判为伪造引用
- **置信度分级**：`SUPPORTED` / `PARTIAL` / `UNSUPPORTED` / `CONTRADICTED` 四档
- **拒答生成**：证据不足时，输出明确的"无法确认"而不是补一个像样的答案
- **审计留痕**：记录每条主张的判定依据（命中了哪个来源的哪一段）

## 风险阈值

| 维度 | 软限 | 硬限 | 超限动作 |
|---|---|---|---|
| 单次回答无来源主张数 | 1 | 3 | 软限降级为"仅供参考"，硬限阻断输出 |
| 数值偏差 | 5% | 20% | 软限标注"数值存疑"，硬限标记 CONTRADICTED |
| 伪造引用数 | 0 | 1 | 硬限：直接阻断并提示模型重写 |
| 单次回答未核验主张占比 | 20% | 50% | 软限要求补充检索，硬限阻断并要求降级回答 |
| 置信度矛盾（语气确定但证据弱） | 1 | 3 | 软限插入不确定性声明，硬限拒绝输出 |

## 使用方式

```python
from hallucination_guard import HallucinationGuard, Claim, Verdict

guard = HallucinationGuard(sources=retrieved_docs)   # source_id -> text

# 1) 拆解 + 核验
claims = guard.decompose(answer_text)
for claim in claims:
    verdict = guard.verify(claim)
    print(claim.text, "→", verdict.status, verdict.evidence)

# 2) 引用校验
fake = guard.check_citations(answer_text, cited_keys=["smith2021"])
if fake:
    raise HallucinationError(f"伪造引用: {fake}")

# 3) 门控
result = guard.gate(answer_text, claims, cited_keys)
if result.action == "BLOCK":
    return guard.fallback_answer(result.reasons)   # 降级为"无法确认"
```

## 最佳实践

1. **核验对象是"主张"不是"段落"** —— 一段话里可能 3 条对、2 条错，整体打分没有意义
2. **数值容差要按业务定** —— 财务金额容差可以到 0.01%，增长率 5% 往往就出问题了
3. **相对时间表述要展开** —— "最近"在核验时必须转成绝对日期区间，否则永远查不到
4. **引用键要来自检索结果，不来自模型** —— 模型自己报的引用键天然不可信，必须由检索侧注入
5. **不确定不等于失败** —— "我没有查到 X 的资料"是好答案；编一个才是坏答案
6. **拒答也要有信息量** —— 告诉用户缺什么证据、需要什么检索词，比空回复有用

## 与现有技能的关系

```
ai-search-engine-automation   →  提供来源集合 (source_id + text)
        ↓
ai-hallucination-guard        →  本技能：核验 + 引用校验 + 拒答
        ↓
ai-prompt-injection-defense   →  输出侧再做一次外泄/诱导检测
        ↓
ai-agent-eval-harness         →  把拒答率/幻觉率纳入回归评测
```

## 相关技能

- [ai-search-engine-automation](../ai-search-engine-automation/) — 检索底座，提供可核验来源
- [ai-agent-eval-harness](../ai-agent-eval-harness/) — 批量评测，含幻觉率指标
- [ai-prompt-injection-defense](../ai-prompt-injection-defense/) — 输出侧安全检测
- [ai-safety-guard-automation](../ai-safety-guard-automation/) — 通用安全护栏
- [ai-document-intelligence](../ai-document-intelligence/) — 文档抽取，常见幻觉来源

## 版本

- v1.0.0
