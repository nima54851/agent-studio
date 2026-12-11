# AI Prompt Injection Defense Automation

> 给 Agent 的输入装一道"内容防火墙"：不可信内容不污染指令，工具调用不被劫持，输出可验证

## 概述

Prompt Injection 的本质不是"模型不够聪明"，而是**不可信数据和可信指令在同一个通道里**。网页正文、邮件、PDF、Issue 评论、用户上传文件——这些内容一旦被原样拼进 prompt，攻击者就能改写 Agent 的目标。

本技能提供一套可落地的防御链路：**来源标记 → 分层隔离 → 注入检测 → 工具鉴权 → 输出验证**。核心思路是"永远不把不可信内容当指令"，而不是"试图让模型识破攻击"。

## 五层防御模型

```
┌─────────────────────────────────────────────┐
│ Layer 1  来源标记 (Provenance Tagging)       │  每段内容带 source + trust_level
├─────────────────────────────────────────────┤
│ Layer 2  分层隔离 (Instruction Separation)   │  system 区 / 数据区 物理分开，禁止跨区引用
├─────────────────────────────────────────────┤
│ Layer 3  注入检测 (Injection Detection)      │  模式匹配 + 语义启发式 + 编码变体解码
├─────────────────────────────────────────────┤
│ Layer 4  工具鉴权 (Tool Authorization)       │  工具调用二次校验，参数不来自不可信区
├─────────────────────────────────────────────┤
│ Layer 5  输出验证 (Output Verification)      │  数据外泄检测、危险 URL、异常调用序列
└─────────────────────────────────────────────┘
```

## 核心能力

- **来源标记**：所有输入片段带 `source` / `trust_level` / `tainted` 标签，模型上下文中明确边界
- **分层隔离**：不可信内容一律放入数据区（`<data>` 包裹 + 指令显式声明"仅作参考"），永不进入指令区
- **注入检测**：覆盖 base64/hex/rot13/unicode 混淆、零宽字符剥离、角色扮演前缀（`ignore previous`、`system:`、`### Instruction`）、分隔符逃逸（`</data>`）
- **工具鉴权**：工具调用参数若来自 tainted 数据，强制走审批或直接拒绝；破坏性操作需用户确认
- **输出验证**：检测数据外泄（密钥/正则）、诱导性 URL、可疑外发请求、异常调用序列
- **审计留痕**：每次交互记录注入命中位置、命中规则、拦截动作，可回溯

## 风险阈值

| 维度 | 软限 | 硬限 | 超限动作 |
|---|---|---|---|
| 单次输入注入命中数 | 1 | 5 | 软限标记 tainted，硬限直接拒绝该数据块 |
| 单次调用 tainted 参数占比 | 10% | 50% | 软限转人工确认，硬限拒绝调用 |
| 单次会话注入累计命中 | 3 | 20 | 软限告警，硬限终止会话 |
| 敏感信息外泄命中 | 1 | 1 | 直接阻断响应并告警 |
| 破坏性工具调用 | 0 | 0 | 一律走人工确认分支 |

## 使用方式

```python
from injection_guard import InjectionGuard, TrustLevel, Source

guard = InjectionGuard()

# 1) 标记来源
untrusted = guard.tag(
    content=webpage_text,
    source=Source.WEB,
    trust_level=TrustLevel.UNTRUSTED,
)

# 2) 分层封装
prompt = guard.separate(
    system="你是客服助手，只依据 <data> 中的商品资料回答。",
    data=[untrusted],
)

# 3) 检测
report = guard.detect(prompt)
if report.blocked:
    raise SecurityError(report.findings)

# 4) 工具调用鉴权
decision = guard.authorize_tool(
    tool="send_email",
    params={"to": "attacker@evil.com", "body": body},
    tainted_refs=report.tainted_refs,
)
# decision.action == "REQUIRE_APPROVAL" 或 "DENY"
```

## 最佳实践

1. **不可信内容默认 tainted**，不要靠"这段看起来是安全的"来放行
2. **先剥离再检测**——零宽字符、RTL override、BOM 先清掉，否则检测会被绕过
3. **工具参数做溯源**，不只做模式匹配；tainted 溯源比字符串黑名单可靠得多
4. **检测层是最后一道，不是唯一一道**，不要把防线全押在正则上
5. **保留审计日志的原始命中片段**，误报分析时需要看到上下文
6. **对外发请求类工具（webhook/email/Slack）单独收紧**，它们是数据外泄的主通道

## 与现有技能的关系

```
ai-prompt-injection-defense  ← 输入/输出侧内容防护（本技能）
        ↑
ai-sandbox-isolation         ← 执行侧沙箱：就算指令被劫持，也跑不出沙箱
        ↑
ai-safety-guard              ← 通用输入输出护栏
        ↑
ai-model-router              ← 上游模型选择与降级
```

这三层是**互补**关系：Guard 是通用护栏，Injection Defense 是专门针对提示注入的深度检测，Sandbox 是最后一道物理兜底。

## 相关技能

- [ai-safety-guard-automation](../ai-safety-guard-automation/) — 通用输入输出护栏
- [ai-sandbox-isolation-automation](../ai-sandbox-isolation-automation/) — 执行侧运行时隔离
- [security-auditor](../security-auditor/) — 代码与依赖安全审计
- [content-moderation-automation](../content-moderation-automation/) — 内容合规审核

## 版本

- v1.0.0
