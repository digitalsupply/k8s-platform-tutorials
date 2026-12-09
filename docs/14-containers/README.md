# 14 · 容器技术：OCI 运行时到排障实战

> 本章解决：容器运行时栈、镜像与 overlayfs、生命周期、网络、存储、安全与排障——八篇编号教程 + 集成索引。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
八篇教程（根目录 01~08 编号文档）→ guides/01 集成索引
labs/ + assets/evidence/（实验与证据）
```

## guides 索引

| guide | 主题 |
|---|---|
| [01-containers-overview.md](guides/01-containers-overview.md) | 八篇依赖序、与 K8s 各章关系、本环境实践、排障分层规范 |

## 教程索引（根目录编号文档）

| 文档 | 主题 |
|---|---|
| [01-oci-runtime-stack.md](01-oci-runtime-stack.md) | OCI 运行时栈（runc/containerd/CRI） |
| [02-images-layers-overlayfs.md](02-images-layers-overlayfs.md) | 镜像与层（overlayfs） |
| [03-container-lifecycle.md](03-container-lifecycle.md) | 容器生命周期 |
| [04-container-network.md](04-container-network.md) | 容器网络 |
| [05-container-storage.md](05-container-storage.md) | 容器存储（06 章存储的容器视角） |
| [06-container-security.md](06-container-security.md) | 容器安全 |
| [07-container-debugging.md](07-container-debugging.md) | 排障 |
| [08-cases.md](08-cases.md) | 本环境案例 |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 运行时 | containerd 2.3.2 |
| 镜像 GC | kubelet 85% 门控从未触发——镜像滞留靠 containerd GC（05 章 guides/03 教训） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | 排障分层：运行时→网络→存储，不跳层猜 | [01](guides/01-containers-overview.md) §4 |
| 2 | 浮动 tag 镜像不可复现——digest 固定 | [01](guides/01-containers-overview.md) §4 |
| 3 | 调试用 ephemeral container，不侵入业务 Pod | [01](guides/01-containers-overview.md) §4 |
