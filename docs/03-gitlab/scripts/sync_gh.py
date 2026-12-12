#!/usr/bin/env python3
"""Sync GitLab main -> GitHub main via GitHub Git Data API (git protocol blocked)."""
import base64
import json
import os
import subprocess
import sys
import time

import urllib.request

TOKEN = os.environ["GH_TOKEN"]
API = "https://api.github.com/repos/digitalsupply/compassio"
LAB = "/tmp/opencode/compassio"  # GitLab clone, main checked out


def api(method, path, body=None):
    url = API + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Content-Type": "application/json",
            "Accept": "application/vnd.github+json",
            "User-Agent": "sync-script",
        },
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            if e.code in (403, 429):  # rate limit / secondary
                time.sleep(3 * (attempt + 1))
                continue
            print(f"HTTP {e.code} on {method} {path}: {e.read()[:300]}")
            sys.exit(1)


# 1. GitHub current main
ref = api("GET", "/git/refs/heads/main")
gh_head = ref["object"]["sha"]
print(f"github main HEAD: {gh_head[:10]}")

gh_tree = api("GET", f"/git/trees/{gh_head}?recursive=1")
gh_paths = {e["path"]: e for e in gh_tree["tree"] if e["type"] == "blob"}
print(f"github blobs: {len(gh_paths)}")

# 2. GitLab main files via working tree (clone is clean at main)
lab_entries = []
for root, dirs, files in os.walk(LAB):
    dirs[:] = [d for d in dirs if d != ".git"]
    for name in files:
        fp = os.path.join(root, name)
        rel = os.path.relpath(fp, LAB).replace(os.sep, "/")
        st = os.stat(fp)
        if os.path.islink(fp):
            mode = "120000"
        elif st.st_mode & 0o111:
            mode = "100755"
        else:
            mode = "100644"
        lab_entries.append((rel, mode, None))
lab_paths = {p for p, _, _ in lab_entries}
print(f"gitlab blobs: {len(lab_entries)}")

to_delete = set(gh_paths) - lab_paths
print(f"to delete on github: {len(to_delete)}")
for p in sorted(to_delete)[:10]:
    print("  del:", p)

# 3. upload changed/new files as blobs
entries = []
failed = []
for i, (path, mode, _sha) in enumerate(sorted(lab_entries)):
    fp = os.path.join(LAB, path)
    with open(fp, "rb") as f:
        content = base64.b64encode(f.read()).decode()
    blob = api("POST", "/git/blobs", {"content": content, "encoding": "base64"})
    entries.append({"path": path, "mode": mode, "type": "blob", "sha": blob["sha"]})
    if (i + 1) % 50 == 0:
        print(f"  blobs {i+1}/{len(lab_entries)}")

print(f"blobs created: {len(entries)}")

# 4. rebuild full tree
tree = api("POST", "/git/trees", {"tree": entries})
print(f"tree: {tree['sha'][:10]}")

# 5. commit
commit = api("POST", "/git/commits", {
    "message": "sync: mirror GitLab main (complete sync, README merged)",
    "tree": tree["sha"],
    "parents": [gh_head],
})
print(f"commit: {commit['sha'][:10]}")

# 6. move ref
api("PATCH", "/git/refs/heads/main", {"sha": commit["sha"]})
print("ref main moved ✓")
