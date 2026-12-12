#!/usr/bin/env bash
# 一键同步三仓：GitLab main → GitHub + gitee + 本机 /root/compassio
# 用法：sync-all.sh [GH_TOKEN] [GITEE_URL]
#   GH_TOKEN    GitHub PAT（repo 权限），不传则跳过 GitHub
#   GITEE_URL   gitee 仓库 URL（含凭据），不传则跳过 gitee
set -euo pipefail

LAB=/tmp/opencode/compassio        # GitLab 克隆
GITEE_CLONE=/tmp/opencode/compassio-gitee
LOCAL=/root/compassio
GH_TOKEN="${1:-${GH_TOKEN:-}}"
GITEE_URL="${2:-${GITEE_URL:-}}"

# ── 0. 前置检查 ──────────────────────────────────────────────
if [[ ! -d "$LAB/.git" ]]; then
  echo "✗ $LAB 不是 GitLab 克隆，先 clone"
  exit 1
fi
cd "$LAB"
git fetch origin main -q || { echo "✗ GitLab fetch 失败"; exit 1; }
LOCAL_HEAD=$(git rev-parse origin/main)
LOCAL_HEAD_SHORT=$(git rev-parse --short origin/main)
echo "GitLab main: $LOCAL_HEAD"
echo

# ── 1. 本机 /root/compassio ──────────────────────────────────
echo "── 同步本机 $LOCAL ──"
if [[ -d "$LOCAL" ]]; then
  # 保留未跟踪文件（如 PDF），用 tar 覆盖跟踪内容
  cd "$LAB"
  tar cf - --exclude=.git . 2>/dev/null | tar xf - -C "$LOCAL" 2>/dev/null
  cd "$LOCAL"
  rm -rf .git
  git init -q -b main 2>/dev/null || true
  git add -A 2>/dev/null
  git -c user.name="sync" -c user.email="sync@local" commit -qm "sync: mirror GitLab main ($LOCAL_HEAD_SHORT)" 2>/dev/null || true
  echo "✓ 本机已同步至 $(git rev-parse --short HEAD)"
else
  echo "✗ $LOCAL 不存在，跳过"
fi
echo

# ── 2. gitee（Git 协议强推）──────────────────────────────────
if [[ -n "$GITEE_URL" ]]; then
  echo "── 同步 gitee ──"
  if [[ ! -d "$GITEE_CLONE/.git" ]]; then
    git clone -q "$GITEE_URL" "$GITEE_CLONE"
  else
    cd "$GITEE_CLONE"
    git remote set-url origin "$GITEE_URL"
    git fetch origin -q
  fi
  cd "$GITEE_CLONE"
  git remote remove gitlab 2>/dev/null || true
  git remote add gitlab "$LAB"
  git fetch gitlab main -q
  git reset --hard gitlab/main -q
  git push origin main --force 2>&1 | tail -1
  echo "✓ gitee 已同步"
else
  echo "── 跳过 gitee（未提供 GITEE_URL）──"
fi
echo

# ── 3. GitHub（Git Data API，git 协议被墙）──────────────────
if [[ -n "$GH_TOKEN" ]]; then
  echo "── 同步 GitHub ──"
  python3 - "$GH_TOKEN" <<'PYEOF'
import base64, json, os, subprocess, sys, urllib.request

TOKEN = sys.argv[1]
API = "https://api.github.com/repos/digitalsupply/compassio"
LAB = "/tmp/opencode/compassio"

def lab_head_short():
    return subprocess.run(["git", "-C", LAB, "rev-parse", "--short", "main"],
                         capture_output=True, text=True).stdout.strip()

def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    import time
    for attempt in range(3):
        try:
            req = urllib.request.Request(API + path, data=data, method=method,
                headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
                         "Accept": "application/vnd.github+json", "User-Agent": "sync-all"})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except Exception:
            if attempt < 2:
                time.sleep(5 * (attempt + 1))
                continue
            raise

# 当前 GitHub main
ref = api("GET", "/git/refs/heads/main")
gh_head = ref["object"]["sha"]

# GitLab 跟踪的文件集（git ls-files，避免误传未跟踪垃圾）
out = subprocess.run(["git", "-C", LAB, "-c", "core.quotePath=false", "ls-files"],
                     capture_output=True, text=True, check=True).stdout
lab_entries = []
for path in out.splitlines():
    if not path:
        continue
    fp = os.path.join(LAB, path.replace("/", os.sep))
    st = os.stat(fp)
    mode = "100755" if st.st_mode & 0o111 else "100644"
    with open(fp, "rb") as f:
        content = base64.b64encode(f.read()).decode()
    blob = api("POST", "/git/blobs", {"content": content, "encoding": "base64"})
    lab_entries.append({"path": path, "mode": mode, "type": "blob", "sha": blob["sha"]})

tree = api("POST", "/git/trees", {"tree": lab_entries})
commit = api("POST", "/git/commits", {
    "message": f"sync: mirror GitLab main ({gh_head[:7]}..{lab_head_short()})",
    "tree": tree["sha"], "parents": [gh_head]})
api("PATCH", "/git/refs/heads/main", {"sha": commit["sha"]})
print(f"✓ GitHub 已同步: {commit['sha'][:10]}")
PYEOF
else
  echo "── 跳过 GitHub（未提供 GH_TOKEN）──"
fi

echo
echo "═══ 同步完成 ═══"
echo "GitLab main: $LOCAL_HEAD"
