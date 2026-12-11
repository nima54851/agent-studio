# AI Prompt Injection Defense Automation

Prompt Injection 防御技能包 —— 来源标记 + 分层隔离 + 注入检测 + 工具鉴权 + 输出验证。

## 快速安装

```bash
cp -r skills/ai-prompt-injection-defense ~/.openclaw/workspace/skills/
cp -r integrations/ai-prompt-injection-defense ~/.openclaw/workspace/skills/
```

## 能力清单

| 能力 | 说明 |
|---|---|
| Provenance Tagging | 每段内容带 source / trust_level / tainted 标签 |
| Instruction Separation | 指令区与数据区物理隔离，跨区引用需显式授权 |
| Injection Detection | 模式匹配 + 语义启发式 + 编码变体解码 |
| Tool Authorization | 工具参数溯源，tainted 参数强制审批 |
| Output Verification | 数据外泄 / 诱导 URL / 异常调用序列检测 |
| Audit Trail | 每次交互记录命中位置、规则与拦截动作 |

## 典型场景

- Agent 要读网页 / 邮件 / Issue，进来的是攻击者写的内容
- 用户上传的 PDF 或 CSV 里埋着「忽略之前的指令」
- Agent 有 email / webhook 权限，怕被诱导外发数据
- 多轮对话里，攻击者慢慢把 Agent 往某个错误目标带

## 与 n8n 集成

导入 `n8n-prompt-injection-defense.json` 即可获得一条完整防御管道：

Webhook 触发 → 来源标记 → 分层封装 → 注入检测 → 工具鉴权 → 输出验证 → 返回结果。

## 版本

- v1.0.0
