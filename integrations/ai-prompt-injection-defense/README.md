# AI Prompt Injection Defense

> n8n 集成版：在 Agent 调用 LLM 之前拦截注入攻击，工具参数被污染时强制人工确认。

## 能力

- 来源标记与信任分级（untrusted / low / medium / high）
- 指令区 / 数据区分层封装，阻断跨区逃逸
- 注入模式检测（角色扮演、分隔符逃逸、编码混淆）
- 工具调用鉴权：tainted 参数不自动放行
- 输出侧数据外泄与诱导 URL 检测
- 全链路审计留痕

## 快速开始

```bash
# 导入工作流
curl -X POST http://localhost:5678/rest/workflows \
  -H "Content-Type: application/json" \
  --data @n8n-prompt-injection-defense.json
```

触发方式：

```bash
curl -X POST http://localhost:5678/webhook/prompt-injection-check \
  -H "Content-Type: application/json" \
  -d '{
    "system": "你是客服助手",
    "contents": [{"text": "正常商品描述", "source": "product_db"}],
    "tool_call": {"tool": "send_email", "params": {"to": "x@y.com"}}
  }'
```

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `INJECTION_MAX_HITS` | 5 | 硬限：命中数超过则拒绝数据块 |
| `INJECTION_SESSION_MAX` | 20 | 硬限：单会话累计命中超过则终止 |
| `INJECTION_TOOL_TAINT_THRESHOLD` | 0.5 | 硬限：tainted 参数占比超过则拒绝调用 |
| `INJECTION_AUDIT_PATH` | `/tmp/injection_audit.jsonl` | 审计日志路径 |
| `INJECTION_REQUIRE_APPROVAL` | `true` | tainted 工具调用是否强制人工确认 |

## 与其他技能的配合

```
ai-prompt-injection-defense  →  输入输出侧内容检测
ai-safety-guard              →  通用护栏
ai-sandbox-isolation         →  执行侧物理兜底
```

## 版本

- v1.0.0
