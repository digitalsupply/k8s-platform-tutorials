# 05 · 多仓库同步实战：从集群内操作 Git 的完整技巧

> 来源：2026-12-12 compassio 三仓（GitLab/GitHub/gitee）同步实战。
> 本章解决：**git 协议被墙怎么推 GitHub、私有 GitLab 怎么从集群拿凭据、多仓一致怎么保证、非 ASCII 路径怎么处理**。
> 前置：[01-gitlab-install-access.md](01-gitlab-install-access.md)（凭据体系）、[04-cicd-gitops-integration.md](04-cicd-gitops-integration.md)（CI/CD 链路）。

---

## 场景背景

一台运维主机上，代码主仓在**内网 GitLab**（`192.168.67.201`），需要同时镜像到
**GitHub**（公开仓）和 **gitee**，并保持本机工作副本最新。三个现实约束：

1. GitHub 的 `git://https://github.com` 协议**不通**（443 被墙），但 `api.github.com` 通；
2. GitLab 是私有的，运维主机上没有明文 token——**token 在 K8s Secret 里**；
3. 文件名大量中文（`docs/30-PostgreSQL运维手册.md`），git 默认 C 引号转义。

---

## 一、从集群内拿 GitLab 凭据（git-credential helper 模式）

集群 Secret 存 token 的标准姿势（本集群 `cicd/gitlab-auth` 实测）：

```bash
# 取 PAT（只读 API 够用；写操作要 read_api+write_repository 权限的 token）
TOKEN=$(kubectl get secret gitlab-auth -n cicd \
  -o jsonpath='{.data.token}' | base64 -d)
USERNAME=$(kubectl get secret gitlab-auth -n cicd \
  -o jsonpath='{.data.username}' | base64 -d)
```

三种用途对应三种 URL 形态：

```bash
# ① git 操作（clone/push）——oauth2 空用户名 + token 作密码
git clone "http://oauth2:${TOKEN}@192.168.67.201/digitalsupply/compassio.git"

# ② REST API（更灵活：列文件、读文件、删文件）
curl -s -H "PRIVATE-TOKEN: $TOKEN" \
  "http://192.168.67.201/api/v4/projects/digitalsupply%2Fcompassio/repository/files/docs%2Fxxx.md?ref=main"

# ③ 文件内容端点返回 base64，解码即得内容
curl -s -H "PRIVATE-TOKEN: $TOKEN" ".../repository/files/<urlencoded-path>?ref=main" \
  | python3 -c "import json,sys,base64; print(base64.b64decode(json.load(sys.stdin)['content']).decode())"
```

**要点**：
- token 权限不足时 API 报 `insufficient_scope`（如只读 token 查 tree 端点）——换权限足够的 token，或退回 git 协议；
- URL 里的路径要 **urlencode**（`docs/30-运维手册.md` → `docs%2F30-...%E8%BF%90...`）；
- 凭据不进 shell history、不进仓库——从 Secret 现取现用。

---

## 二、git 协议被墙：GitHub Git Data API 直建（核心技巧）

GitHub 的 git 端点不通但 API 通时，用 **Git Data API** 逐对象建仓：

```text
POST /git/blobs       每个文件 → base64 内容 → blob sha
POST /git/trees       全部 blob 条目 → 一棵整树 sha
POST /git/commits     树 + 父提交 → commit sha
PATCH /git/refs/heads/main   移动分支 ref
```

完整脚本骨架（实测 242 文件全量同步）：

```python
import base64, json, os, subprocess, urllib.request

API = "https://api.github.com/repos/<owner>/<repo>"

def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
        headers={"Authorization": f"Bearer {TOKEN}",
                 "Content-Type": "application/json",
                 "Accept": "application/vnd.github+json"})
    # 网络抖动必须重试（API 偶发超时，实测）
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read()) if r.read() else None
        except Exception:
            if attempt < 2: time.sleep(5 * (attempt + 1)); continue
            raise

# 1. 目标仓当前 main
head = api("GET", "/git/refs/heads/main")["object"]["sha"]

# 2. 源仓文件集（用 git ls-files 而非文件系统遍历！）
out = subprocess.run(["git", "-c", "core.quotePath=false", "-C", LAB, "ls-files"],
                     capture_output=True, text=True, check=True).stdout
entries = []
for path in out.splitlines():
    mode = "100755" if os.stat(f"{LAB}/{path}").st_mode & 0o111 else "100644"
    content = base64.b64encode(open(f"{LAB}/{path}", "rb").read()).decode()
    blob = api("POST", "/git/blobs", {"content": content, "encoding": "base64"})
    entries.append({"path": path, "mode": mode, "type": "blob", "sha": blob["sha"]})

# 3. 整树 + 提交 + 移 ref
tree = api("POST", "/git/trees", {"tree": entries})
commit = api("POST", "/git/commits", {
    "message": "sync: mirror GitLab main", "tree": tree["sha"], "parents": [head]})
api("PATCH", "/git/refs/heads/main", {"sha": commit["sha"]})
```

**三个实测坑**：

| 坑 | 现象 | 解 |
|---|---|---|
| 文件集取错 | 用 `os.walk` 遍历工作树 → **未跟踪垃圾（`__pycache__/*.pyc`）被传上去了** | 用 `git ls-files`（只列跟踪文件） |
| C 引号路径 | `git ls-files` 默认把中文路径输出成 `"\345\205\250..."` → open() 找不到文件 | `-c core.quotePath=false` |
| API 抖动 | 偶发 `socket.timeout` | api() 包重试（3 次递增等待） |

---

## 三、gitee / 普通远端：强推同步（历史分叉时）

gitee 的 main 已有独立历史（分叉 32 个提交）时，"彻底同步"意味着**重置对齐**：

```bash
git remote add gitlab "http://oauth2:${TOKEN}@192.168.67.201/.../compassio.git"
git fetch gitlab main
git reset --hard gitlab/main          # 本地 main 对齐 GitLab
git push origin main --force          # 强推覆盖远端历史
```

**强推的风险与前提**：
- 远端**没有别人基于旧历史的工作**才可强推（镜像仓场景成立；协作仓禁用）；
- 强推后远端历史与 GitLab 完全一致——"不分版本"的语义；
- 协作仓的正确姿势是 `git pull --rebase` + 正常 push（保留双方历史）。

---

## 四、非快进被拒：rebase 再推

多人协作时 push 报 `! [rejected] main -> main (fetch first)`：

```bash
git fetch origin main
git log --oneline HEAD..origin/main   # 看对方新增了什么
git rebase origin/main               # 把我的提交垫到对方之上
git push origin main
```

**rebase 冲突**：`git status` 看冲突文件 → 手工解 → `git add` → `git rebase --continue`；
rebase 中途想放弃：`git rebase --abort` 回到原状态。

---

## 五、ArgoCD 卡住不自动同步时

GitOps 部署 Argo 应用 rev 停更（实测卡了半个月）：

```bash
# 刷新注解踢 Argo 重新 fetch
kubectl -n argocd patch app <app> --type merge \
  -p '{"metadata":{"annotations":{"argocd.argoproj.io/refresh":"normal"}}}'
# 之后看 sync 状态
kubectl -n argocd get app <app> \
  -o jsonpath='{.status.sync.status}{" rev="}{.status.sync.revision}'
```

**注意**：这通常说明 refresh 链路有故障（webhook/轮询），注解只是临时踢一脚——
根治要查 Argo 的 repo-server 日志和 GitLab webhook 配置。

---

## 六、CI/CD 链路验证（push 之后）

push 到 GitLab main 后，Tekton webhook 应自动触发流水线：

```bash
# 最新流水线运行
kubectl get pipelinerun -n cicd -o custom-columns='NAME:.metadata.name,STATUS:.status.conditions[0].type' \
  --sort-by=.status.startTime | tail -3
# 确认构建的 commit（params 里的 git-revision）
kubectl get pipelinerun <run> -n cicd \
  -o jsonpath='{.spec.params[?(@.name=="git-revision")].value}'
```

镜像构建完 Argo 同步（kustomization.yaml 的 newTag 被 promote 更新）→ Deployment 滚动。
**secret 变更不触发 rollout**——改了 env 类配置要手动 `kubectl rollout restart`。

---

## 七、验证同步结果的三个层次

```bash
# ① commit 一致（git 协议通的远端）
git ls-remote <url> main | cut -f1

# ② 文件集一致（API 远端）——路径集合 diff 为空即一致
#    注意中文路径排序：GitHub API 返回序 vs git ls-tree 序不同，用集合而非 diff

# ③ 内容抽查（关键文件）——API contents 端点解 base64 验关键串
```

三层都过才算"彻底同步"——commit 相同 ≠ 内容相同（force push 后 GitHub API
同步的 commit 天然不同，②③ 才是权威）。

---

## 八、一键同步脚本模式

把上述串起来（本机实测可用）：

```bash
sync-all.sh <GH_TOKEN> <GITEE_URL>
  ├─ GitLab fetch（源）
  ├─ 本机副本：tar 覆盖 + git init（保留未跟踪文件如 PDF）
  ├─ gitee：reset --hard + push --force
  └─ GitHub：Git Data API 全量同步（ls-files + 重试）
```

**本机副本同步的坑**：`/root/compassio` 旧 git 历史与源仓不兼容（fetch 报
`revision walk setup failed`）——tar 覆盖 + 重建 git 比 git fetch 干净；
commit message 里别用 `$(git rev-parse HEAD)`（首次 commit 前 HEAD 不存在，报
`fatal: ambiguous argument`）——用源仓 hash。

---

## 附：本次实战的完整时间线

```text
2026-12-12
├─ GitLab main 推送（README 合并 + 讯飞接入 + 预取修复）
├─ GitHub 同步：Git Data API 首次全量（242 文件，2 个 pyc 垃圾误传后清理）
├─ gitee 同步：reset --hard + force push（32 提交分叉重置）
├─ 一键脚本 sync-all.sh 落地（修 3 个坑：ls-files/quotePath/重试）
└─ GitHub Release v0.2（API 建 tag + release，git 协议受限环境的产物）
```
