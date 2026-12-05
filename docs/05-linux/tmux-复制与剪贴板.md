# tmux 复制与剪贴板工作流（Win + Xshell + SSH + tmux + opencode）

> 本章场景：Windows 本机用 **Xshell** 通过 SSH 登录到 Linux 服务器，服务器上以
> `tmux new -As opencode` 开会话并运行 **opencode**。本文记录如何把 opencode
> 的输出从 tmux 里复制出来。`Ctrl-b` + `[` 进入复制模式已实测可用。

## 1. 环境与按键前提

| 项 | 值 |
|---|---|
| 客户端 | Windows + Xshell（SSH） |
| 服务器 | Linux（无 GUI，无图形剪贴板） |
| 会话 | `tmux new -As opencode` → 运行 opencode |
| tmux 前缀键 | 默认 `Ctrl-b`（先按 `Ctrl`+`b`，再按下一个键） |

服务器是无图形界面的，**Linux 端本身没有系统剪贴板**。所以"复制"分两种目标：
- 在 **tmux 内部**复制粘贴（默认，无需任何工具）；
- 复制到 **Windows 本机剪贴板**（要粘到 Xshell/tmux 之外的应用），需要额外配合。

## 2. 在 tmux 内复制粘贴（核心，已验证）

适合：把 opencode 输出粘到 tmux 里另一个窗口、或会话内反复引用。

1. **进入复制模式**：`Ctrl-b` 然后 `[`
2. **移动光标到要复制内容的开头**：方向键 / `PageUp` / `PageDown`，`Ctrl-u`/`Ctrl-d` 半页滚动
3. **开始选择**：按 `空格` 进入选择，移动到结尾，再按 `空格` 结束选择
   （`}` 缩小、`{` 扩大选择范围；`/` 搜索定位，`n` 下一个匹配）
4. **复制到 tmux 缓冲区**（yank）：`Ctrl-b` 然后 `]`
5. **粘贴**：在任意 tmux 窗口按 `Ctrl-b` 然后 `p`

> 复制的内容只存在 tmux 缓冲区，能在 tmux 内粘贴，但**粘不到 tmux 外**。

## 3. 复制到 Windows 本机剪贴板

服务器无 GUI、Linux 端没有剪贴板，要拿到 Windows 剪贴板有两条实用路径。

### 3.1 用 Xshell 的鼠标选择（最省事，推荐）

Xshell 默认支持"终端里鼠标选定即复制到 Windows 剪贴板"。但 tmux 默认会拦截鼠标，
所以前提是 **tmux 的 mouse 处于关闭状态**（默认就是关闭的，除非之前开过）：

```
Ctrl-b :  set -g mouse off
```

关闭后，直接在 Xshell 终端里**用鼠标拖选** opencode 的输出，选定即复制到 Windows 剪贴板，
可粘到任意 Windows 应用。**右键**则在 Xshell 里粘贴（把 Windows 剪贴板内容发到服务器）。

> 若你之前开了 `set -g mouse on`，tmux 会接管鼠标、Xshell 选不到，需先关掉。

### 3.2 copy-pipe 到文件再取回（适合大段、要留档）

复制模式选好内容后，用 `copy-pipe` 把选中文本管道到文件：

```
Ctrl-b :  copy-pipe "cat > /tmp/opencode-out.txt"
```

选好 → 执行上面命令，内容即写入 `/tmp/opencode-out.txt`。再在 Xshell 里用 `sz` / `scp`
把文件拉回 Windows，或直接 `cat` 后用 3.1 的鼠标选择复制。

## 4. 实用提示

- **开鼠标选大段更顺手**：若想用 tmux 内部鼠标选择，`Ctrl-b : set -g mouse on`；
  但开了之后 Xshell 的鼠标选择会被 tmux 接管，要复制到 Windows 剪贴板就改用 tmux
  复制模式 + `copy-pipe`（见 3.2）。
- **长内容别硬拖**：opencode 整篇输出很长，在 tmux 里拖选容易选歪。更稳的是让 opencode
  直接**写到文件**（用其 write 工具），再 `cat` 文件或取文件，比手动复制长文本可靠。
- **Xshell 复制/粘贴键**：Xshell 默认右键粘贴、鼠标选定复制；也可在「工具 → 选项 →
  键盘和鼠标」里自定义 Ctrl+C/Ctrl+V 行为，避免与 tmux / 服务器端冲突。

## 5. 速查表

| 操作 | 按键 |
|---|---|
| 进入 tmux 复制模式 | `Ctrl-b` `[` |
| 开始 / 结束选择 | `空格` / `空格` |
| 复制到 tmux 缓冲区（yank） | `Ctrl-b` `]` |
| 在 tmux 内粘贴 | `Ctrl-b` `p` |
| 关闭 tmux 鼠标（让 Xshell 选择生效） | `Ctrl-b :` `set -g mouse off` |
| 复制选中内容到文件 | `Ctrl-b :` `copy-pipe "cat > /tmp/xxx.txt"` |

## 6. tmux 版本差异与 opencode 鼠标配置（实测对比）

> 场景：Rocky Linux 9.6（本机）vs Ubuntu/Debian 系（10.0.0.1），两台机器都跑
> `tmux new -As opencode` + opencode，但复制行为和标签页点击表现不同。

### 6.1 根因

tmux 3.8（2026 年）默认 `mouse on`，而 tmux 3.3a 及更早版本默认 `mouse off`。
`mouse on` 时 tmux 拦截鼠标事件，与 copy-mode 的鼠标选择冲突，导致
`Ctrl-b` + `[` 进入 copy-mode 后鼠标选区失效。

opencode TUI 默认开启鼠标捕获（`"mouse": true`），但标签页点击依赖鼠标事件
传递——若 tmux 的 mouse 模式不正确，标签页无法点击。

### 6.2 两台机器配置对比

| 配置项 | 10.0.0.1（能用） | Rocky 9.6 本机（修复前 → 修复后） |
|---|---|---|
| tmux 版本 | 3.3a | 3.2a → **升级到 3.8** |
| `~/.tmux.conf` | 无 | 需显式 `set -g mouse off` |
| `default-terminal` | tmux-256color | `screen` → **tmux-256color** |
| `mouse` | off（3.3a 默认） | on（3.8 默认）→ **off** |
| `escape-time` | 500（默认） | 10 |
| `set-clipboard` | external（默认） | on |
| `allow-passthrough` | off（默认） | on |
| `terminal-overrides` | 无 | `,*256col*:Tc` |
| opencode `cli.json` | 无（全默认） | opencode-tabs 插件 → **已删除** |
| opencode 版本 | 未知 | v2.4.5 |
| `COLORTERM` | 空 | truecolor |

### 6.3 修复步骤（Rocky Linux 9.6）

**问题 1：tmux 3.2a 太旧**

Rocky Linux 9 自带 tmux 3.2a（2021 年），鼠标协议支持差。从 galaxy4.net
获取 RHEL 9 兼容的 tmux 3.8 RPM：

```bash
curl -kLO "https://galaxy4.net/repo/RHEL/9/x86_64/tmux-3.8-1.el9.x86_64.rpm"
rpm -Uvh tmux-3.8-1.el9.x86_64.rpm
tmux kill-server   # 杀掉旧 server
```

**问题 2：`default-terminal screen` 不支持 SGR 鼠标协议**

创建 `~/.tmux.conf`：

```tmux
set -g default-terminal "tmux-256color"
set -g mouse off              # 关键：3.8 默认 on，必须显式关掉
set -ga terminal-overrides ",*256col*:Tc"
set -g set-clipboard on
set -g allow-passthrough on
set -gs escape-time 10
```

**问题 3：opencode-tabs 插件与 mouse off 的取舍**

opencode-tabs 插件提供可点击的会话标签页，但依赖鼠标事件传递。
`mouse off` 后 copy-mode 正常但标签页无法点击；`mouse on` 后标签页可点击
但 copy-mode 鼠标选择失效。两者互斥（opencode 已知限制，详见
[GitHub issue #57472](https://github.com/anomalyco/opencode/issues/57472)）。

最终选择：**删除插件，保持 mouse off**，用 copy-mode 复制文字。

### 6.4 最终可用配置

`~/.tmux.conf`：

```tmux
set -g default-terminal "tmux-256color"
set -g mouse off
set -ga terminal-overrides ",*256col*:Tc"
set -g set-clipboard on
set -g allow-passthrough on
set -gs escape-time 10
```

`~/.config/opencode/cli.json`：

```json
{
  "$schema": "https://opencode.ai/v2/cli.json",
  "plugins": []
}
```

重启：`tmux kill-server && tmux new -As opencode`，然后进 opencode。
`Ctrl-b` + `[` 进入 copy-mode，鼠标选区正常工作。

## 7. 相关章节

- [07 systemd 与启动流程](07-systemd-boot.md)：启动与排障时查看 systemd 各阶段耗时。
- [10 固件与启动 BIOS/UEFI](10-firmware-bios-uefi.md)：本机 UEFI + GPT + ESP 的启动链与排障映射。
