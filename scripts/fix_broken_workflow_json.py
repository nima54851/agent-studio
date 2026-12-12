#!/usr/bin/env python3
"""修复 agent-studio 仓库中 5 个损坏的 n8n JSON 文件（CI 的 JSON 语法检查会拦截）"""
import json, os, sys

ROOT = "/root/.openclaw/workspace/projects/agent-studio"

FIXES = {
    # 1) discord: jsCode 字符串内部混入真实换行符 → 转义
    "integrations/discord-ai-bot/discord-workflow.json": [
        (b'_`\n  }\n};"', b'_`\\n  }\\n};"'),
    ],
    # 2) data-pipeline: slack text 字符串未闭合 + 混入 JS 表达式 → 改为 n8n 表达式
    "integrations/data-pipeline-automation/workflow.json": [
        (b'rows at " + new Date().toISOString()}}', b'rows at {{$now}}"}}'),
    ],
    # 3) twitter: JSON 内出现 // 行注释
    "integrations/social-media-automation/n8n-twitter-auto-post.json": [
        (b'"0 */2 * * *"  // Every 2 hours', b'"0 */2 * * *"'),
    ],
    # 4) customer-journey: key 缺右引号 + n8n 参数未放入 parameters
    "integrations/customer-journey-analytics-automation/n8n-journey-analytics.json": [
        (b'"model: "gpt-4",', b'"model": "gpt-4",'),
    ],
    # 5) code-review: messages.value 数组少一层闭合
    "integrations/code-review-automation/code-review-workflow.json": [
        (b'\n            }\n          ]\n        },\n        "options": {}',
         b'\n              ]\n            }\n          ]\n        },\n        "options": {}'),
    ],
}


def apply(path, subs):
    p = os.path.join(ROOT, path)
    raw = open(p, "rb").read()
    orig = raw
    for old, new in subs:
        if old not in raw:
            print(f"  ❌ {path}: pattern not found -> {old[:60]!r}")
            return None
        if raw.count(old) != 1:
            print(f"  ❌ {path}: pattern not unique ({raw.count(old)}) -> {old[:60]!r}")
            return None
        raw = raw.replace(old, new)
    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception as e:
        print(f"  ❌ {path}: still invalid JSON after fix: {e}")
        return None
    return raw, data


def nest_customer_journey(data):
    """把节点顶层的 operation/model/prompt 与 operation/channel/message 归位到 parameters"""
    for n in data.get("nodes", []):
        t = n.get("type", "")
        if t == "n8n-nodes-base.openAi":
            params = n.setdefault("parameters", {})
            for k in ("operation", "model", "prompt"):
                if k in n:
                    params[k] = n.pop(k)
        elif t == "n8n-nodes-base.slack":
            params = n.setdefault("parameters", {})
            for src, dst in (("operation", "resource"), ("channel", "channel"), ("message", "text")):
                if src in n:
                    params[dst] = n.pop(src)
    return data


ok = True
for path, subs in FIXES.items():
    res = apply(path, subs)
    if res is None:
        ok = False
        continue
    raw, data = res
    if "customer-journey" in path:
        data = nest_customer_journey(data)
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8") + b"\n"
    open(os.path.join(ROOT, path), "wb").write(raw)
    # 复验
    json.loads(open(os.path.join(ROOT, path), encoding="utf-8").read())
    print(f"  ✅ {path} ({len(raw)} bytes, valid JSON)")

if not ok:
    sys.exit(1)

print("\n=== 全仓库 JSON 复验（recursive=True，对齐 CI 应检范围）===")
import glob
bad = []
allj = glob.glob(os.path.join(ROOT, "**", "*.json"), recursive=True)
for f in allj:
    try:
        with open(f, encoding="utf-8") as fp:
            json.load(fp)
    except Exception as e:
        bad.append((os.path.relpath(f, ROOT), str(e)[:70]))
print(f"total={len(allj)} bad={len(bad)}")
for f, e in bad:
    print("  ❌", f, "|", e)
sys.exit(1 if bad else 0)
