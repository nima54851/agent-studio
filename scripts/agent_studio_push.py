#!/usr/bin/env python3
"""
agent-studio GitHub API 上传脚本（git push 443 不通时的退路）
- Contents API PUT（带 sha 刷新 + 退避重试）
- 失败自动回退 Git Data API（blob -> tree -> commit -> PATCH ref）
用法: python3 scripts/agent_studio_push.py <file...>
"""
import base64, json, os, time, urllib.request, urllib.error, sys

TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
if not TOKEN:
    sys.exit("❌ 未设置 GH_TOKEN / GITHUB_TOKEN 环境变量，拒绝硬编码 token")
REPO = "nima54851/agent-studio"
BRANCH = "main"
API = "https://api.github.com"
ROOT = "/root/.openclaw/workspace/projects/agent-studio"


def api(method, path, payload=None, retries=4):
    url = f"{API}{path}"
    body = json.dumps(payload).encode() if payload is not None else None
    last = ({}, 0)
    for attempt in range(retries):
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("Authorization", f"token {TOKEN}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("Content-Type", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode()), r.status
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {"message": raw[:200].decode("utf-8", "ignore")}
            last = (parsed, e.code)
            if e.code in (400, 403, 409, 422) and attempt < retries - 1:
                time.sleep(1.0 * (attempt + 1))
                continue
            return parsed, e.code
        except Exception as e:
            last = ({"message": f"{type(e).__name__}: {e}"}, 0)
            if attempt < retries - 1:
                time.sleep(1.0 * (attempt + 1))
                continue
            return last
    return last


def get_sha(path):
    r, st = api("GET", f"/repos/{REPO}/contents/{path}?ref={BRANCH}")
    return r.get("sha") if st == 200 else None


def put_contents(path, content, message):
    b64 = base64.b64encode(content.encode("utf-8")).decode()
    sha = get_sha(path)
    payload = {"message": message, "content": b64, "branch": BRANCH}
    if sha:
        payload["sha"] = sha
    r, st = api("PUT", f"/repos/{REPO}/contents/{path}", payload)
    if st in (200, 201):
        return True, r["commit"]["sha"][:8]
    return False, f"{st} {r.get('message')}"


def put_gitdata(path, content, message):
    """Contents API 失败时的退路：Git Data API"""
    blob = api("POST", f"/repos/{REPO}/git/blobs",
               {"content": content, "encoding": "utf-8"})
    if blob[1] not in (200, 201):
        return False, f"blob {blob[1]} {blob[0].get('message')}"
    blob_sha = blob[0]["sha"]
    ref = api("GET", f"/repos/{REPO}/git/ref/heads/{BRANCH}")
    base_tree = ref[0]["object"]["sha"]
    tree = api("POST", f"/repos/{REPO}/git/trees",
               {"base_tree": base_tree,
                "tree": [{"path": path, "mode": "100644", "type": "blob", "sha": blob_sha}]})
    if tree[1] not in (200, 201):
        return False, f"tree {tree[1]} {tree[0].get('message')}"
    tree_sha = tree[0]["sha"]
    commit = api("POST", f"/repos/{REPO}/git/commits",
                 {"message": message, "tree": tree_sha, "parents": [base_tree]})
    if commit[1] not in (200, 201):
        return False, f"commit {commit[1]} {commit[0].get('message')}"
    commit_sha = commit[0]["sha"]
    refup = api("PATCH", f"/repos/{REPO}/git/refs/heads/{BRANCH}",
                {"sha": commit_sha, "force": False})
    if refup[1] not in (200, 201):
        return False, f"ref {refup[1]} {refup[0].get('message')}"
    return True, commit_sha[:8]


def push_file(rel_path, content=None, message=None):
    if content is None:
        content = open(os.path.join(ROOT, rel_path), encoding="utf-8").read()
    msg = message or f"🤖 新增 {rel_path}"
    ok, info = put_contents(rel_path, content, msg)
    if ok:
        return True, info, "contents"
    ok2, info2 = put_gitdata(rel_path, content, msg)
    if ok2:
        return True, info2, "gitdata(fallback)"
    return False, f"contents:{info} | gitdata:{info2}", "failed"


if __name__ == "__main__":
    files = sys.argv[1:]
    for f in files:
        ok, info, how = push_file(f)
        print(("✅" if ok else "❌"), f, f"[{how}]", info)
        time.sleep(0.8)
