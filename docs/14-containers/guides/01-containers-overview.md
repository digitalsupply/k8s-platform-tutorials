# 01 · 容器技术全景：运行时、镜像、网络、存储与排障

> **主题**：容器技术八篇笔记的知识集成索引（OCI 运行时→镜像→生命周期→网络→存储→安全→排障→案例）
> **实测**：本环境实测（assets/evidence/）；笔记本身为教程层
> **原篇索引**：见 §4

---

## 1. 知识地图（八篇依赖序）

```text
01 OCI 运行时栈（runc/containerd/CRI）
   → 02 镜像与层（overlayfs）
   → 03 容器生命周期（创建→运行→停止）
   → 04 容器网络（veth/bridge/netns）
   → 05 容器存储（mount/volume）
   → 06 容器安全（rootless/seccomp）
   → 07 排障（inspect/exec/日志）
   → 08 案例（本环境实测）
```

## 2. 与 K8s 的关系（跨章引用）

- 运行时层 → 01 章 guides/02（Pod/Service 观测）
- 存储层 → 06 章 guides/03（PV/PVC——容器存储的 K8s 抽象）
- 网络层 → 07 章 guides/02（Service 数据面）

## 3. 本环境实践（08-cases 实测）

containerd 2.3.2 运行时、镜像 GC 行为（05 章 guides/03 的 kubelet 85% 门控教训）、节点磁盘水位（05 章 guides/01）。

## 4. 推荐规范

- **排障分层**：运行时（crictl）→ 网络（netns/veth）→ 存储（mount）——不跳层猜
- **镜像供应链**：基础镜像最小化 + digest 固定（ floating tag 教训，06 章 guides/04 坑 12）
- **调试用 ephemeral container**：不侵入业务 Pod（07 篇）

## 5. 原篇索引

| 原篇 | 主题 |
|---|---|
| [01-oci-runtime-stack.md](../01-oci-runtime-stack.md) ~ [08-cases.md](../08-cases.md) | 八篇教程（根目录编号文档）+ `labs/` + `assets/evidence/` |
