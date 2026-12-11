# AI Prompt Injection Defense

n8n 集成版：Prompt Injection 防御管道 —— 标记来源 → 分层封装 → 注入检测 → 工具鉴权 → 输出验证。

## 能力

- 来源标记与信任分级
- 指令区 / 数据区隔离封装
- 注入模式检测与拦截
- 工具调用鉴权（tainted 参数走审批）
- 输出外泄检测
- 审计留痕
