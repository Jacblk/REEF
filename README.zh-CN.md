# REEF

[English](README.md) | 简体中文

**REEF** 是一个开源、本地优先（local-first）的自主 AI **成员（Member）** 运行时与桌面端应用。它为长期存在的 AI Agent 提供清晰的身份、记忆、凭据与执行隔离边界。

> **当前状态：** 早期研究原型（`v0.2.3-dev.0`）。核心服务与虚拟机托管面向 **Linux x64**；Electron 桌面端支持 Linux、macOS 和 Windows（可通过 SSH 连接远程 Linux 核心主机，或直接打开离线交互预览体验界面）。

## REEF 能做什么

- **为每个 AI 成员分配独立 Linux 虚拟机（Habitat）：** 每个成员可以拥有独立的 Debian QEMU/KVM 虚拟机，并在客机内拥有 root 权限——可以装软件、写代码、跑长期服务，同时与你的宿主机和其他成员保持隔离。
- **API 密钥与账号凭据严格留在宿主机：** 模型凭据（API Key 和订阅登录信息）仅保存在 Core 宿主机的私有存储中，永远不会进入虚拟机镜像、磁盘、工具通道或共享目录。
- **自带模型，不强行绑定默认供应商：** 支持 OpenAI、Anthropic、DeepSeek、Gemini、OpenRouter、Kimi、通义千问（Qwen）、智谱 GLM、MiniMax、xAI、Groq、Mistral、自定义 HTTPS 网关，以及 **Ollama**、**LM Studio** 等本地回环服务（无需 API Key）。每个成员可单独绑定自己的模型连接。
- **持续私聊、混合群聊与自主唤醒：** 支持与成员进行持续的一对一私聊、人与多个 AI 成员共同参与的群聊（支持 `@` 提及唤醒）、长期记忆管理，以及由成员自主配置的唤醒与休息规则——即使关闭桌面窗口，后台服务仍会按规则运行。
- **零第三方依赖的 Python 核心：** `reef` Python 核心包仅使用 Python 3.11+ 标准库，无任何外部运行时依赖。

## 快速开始

**Reef Remote** · [macOS / Windows / Linux](https://github.com/Jacblk/REEF/releases/latest) · **Reef Core** · [Linux amd64 DEB](docs/desktop-release.md#choose-a-package) · [SSH](docs/managed-ssh.md)

**Linux x64** · [Reef Desktop 0.2.1 `.deb` 安装包](https://github.com/Jacblk/REEF/releases/tag/v0.2.1) → **Reef** → **创建本地 Reef** → **申请新成员** · [安装指南](docs/desktop-release.md#first-launch)

根据你的目的，选择最合适的一条上手路径：

1. [只想先看看桌面端界面（最快，无需虚拟机和 API Key）](#1-体验桌面端界面最快无需虚拟机和-api-key)
2. [在 Linux 上完整部署（Core 后台服务 + 桌面端）](#2-在-linux-上完整部署core-服务--桌面端)
3. [仅用 Python 体验最小离线命令行（成员注册表）](#3-体验最小离线命令行无需虚拟机和-api-key)

---

### 1. 体验桌面端界面（最快，无需虚拟机和 API Key）

启动桌面端后，直接点击 **打开交互预览（Open Interactive Preview）**，即可在本地用内置示例数据体验对话、成员管理与各项控制功能，无需提前配置 Core 服务或模型密钥。

#### 方式 A：下载 Linux x64 预构建安装包

[Reef Desktop 0.2.1](https://github.com/Jacblk/REEF/releases/tag/v0.2.1) · [`.deb` / AppImage / SHA256SUMS](docs/desktop-release.md#linux-x64-with-local-core)

> 当前早期版本尚未进行代码签名。关于无 FUSE 环境下的运行方式、卸载命令与本地打包流程，请查看 [Linux 桌面端发布指南](docs/desktop-release.md)。

#### 方式 B：从源码运行（支持 Linux / macOS / Windows）

需要 **Node.js 22.12+**（22.x 系列）：

```sh
cd desktop
npm ci
npm run dev:electron
```

---

### 2. 在 Linux 上完整部署（Core 服务 + 桌面端）

**创建本地 Reef** → [安装指南](docs/desktop-release.md#first-launch) · **自建 Core / SSH** ↓

#### 环境准备

- **Python 3.11+**（CI 在 3.11 与 3.14 上持续测试；`reef` 核心无需安装第三方 Python 包）
- **非 root Linux 用户**，并具备 KVM 权限（`/dev/kvm`）、`qemu-system-x86_64` 与 `mkfs.ext4`（用于创建与运行成员虚拟机）
- **一份基础 Debian 13 (trixie) amd64 客机磁盘镜像**，使用仓库内置脚本一次性构建即可（详见 [Debian 客机镜像构建指南](docs/debian-guest.md)）

#### 第 1 步：构建基础 Debian 客机镜像（一次性）

在安装了 `mmdebstrap`、`uidmap`、`guestfish` 等依赖的 Debian 13 amd64 机器上执行（完整前置依赖见 [docs/debian-guest.md](docs/debian-guest.md)）：

```sh
umask 077
mkdir -p "$HOME/reef-images"
export DEBIAN_IMAGE="$HOME/reef-images/trixie-amd64.raw"
python3 -I -B tools/build_debian_guest.py "$DEBIAN_IMAGE"
```

#### 第 2 步：初始化私有 Core 配置目录

选择一个较短的私有目录路径（Unix 套接字路径受系统长度限制）：

```sh
export REEF_CORE_ROOT="$HOME/.reef-core"
python3 -B -m reef.core --root "$REEF_CORE_ROOT" init --image "$DEBIAN_IMAGE"
```

> **关于备份：** 异地备份完全是可选项。不配置第二台机器或备份密钥也能正常安装和运行 REEF，但宿主机损坏可能导致本地数据丢失。详见 [恢复范围与可选异地备份](docs/restricted-recovery.md)。

#### 第 3 步：添加模型连接

REEF 不会预设全局默认模型，运行成员前至少需要注册一个模型连接：

```sh
# 方式 A：使用内置云端 API Key 预设（如 anthropic、openai、deepseek、gemini、openrouter、qwen、kimi 等）
python3 -B -m reef.core --root "$REEF_CORE_ROOT" login anthropic --model <MODEL_ID>

# 方式 B：连接本机模型服务（Ollama 或 LM Studio，无需 API Key）
python3 -B -m reef.core --root "$REEF_CORE_ROOT" register-local \
  --connection local-ollama --provider Ollama --model llama3.2

# 方式 C：配置自定义 OpenAI 兼容或 Anthropic 兼容接口
python3 -B -m reef.core --root "$REEF_CORE_ROOT" register-api-key \
  --provider Custom --connection my-gateway --protocol openai-chat \
  --endpoint https://gateway.example.com/v1/chat/completions --model <MODEL_ID>
python3 -B -m reef.core --root "$REEF_CORE_ROOT" set-api-key --connection my-gateway

# 查看当前已注册的模型连接
python3 -B -m reef.core --root "$REEF_CORE_ROOT" connections
```

在桌面端 **设置与系统 → 授权中心** 可以为每个登记关联各自的 Codex CLI 登录，或通过设备码登录 GitHub Copilot、Grok Build 和 Kimi Code。Codex、Grok 和 Kimi Code 需在 Core 主机安装官方客户端。详见 [模型连接与认证](docs/model-authentication.md) 和 [订阅账号](docs/browser-signin.md)。

#### 第 4 步：启动 Core 后台服务

```sh
python3 -B -m reef.core --root "$REEF_CORE_ROOT" serve
```

Core 仅通过归当前用户私有的本地 Unix Socket（`control.sock`，带 Linux `SO_PEERCRED` 身份校验）提供控制接口，不会对外监听网络端口。

#### 第 5 步：连接桌面端

1. 启动 **Reef 桌面端**（预构建安装包或 `npm run dev:electron`）。
2. 进入 **设置 → 连接（Settings → Connections）**：
   - **本机 Linux：** 选择 **Local Linux**，填入你的 `$REEF_CORE_ROOT` 路径（使用预构建 Linux 安装包时，仓库路径留空即可）。
   - **远程 SSH（macOS / Windows / 另一台 Linux）：** 选择 **Remote SSH**，填入 SSH 主机信息、远程的 `$REEF_CORE_ROOT` 以及远程 REEF 仓库路径。所有凭据与数据库都只留在 Linux 宿主机上。
3. 点击 **测试连接（Test Connection）**，通过后点击 **连接（Connect）**。
4. 连接成功后，即可在桌面端创建成员、分配 QEMU CPU/内存/磁盘、发起私聊或群聊，并查看系统状态。关闭桌面窗口不会停止 Core 服务或正在运行的成员。

> **旧版 Tk 客户端：** 过渡期内仍保留 Linux 单文件 Tk 客户端（`python3 -B tools/reef_desktop.py --root "$REEF_CORE_ROOT"`），详见 [桌面端服务文档](docs/desktop-service.md#open-reef-manually)。

---

### 3. 体验最小离线命令行（无需虚拟机和 API Key）

如果你只想在本地用纯 Python 3.11+ 快速体验 REEF 的成员注册流程和幂等操作回执（不需要 QEMU、网络或模型密钥），可以直接在仓库根目录运行成员注册表命令行：

```sh
mkdir -p .reef-members-local
python3 -B -m reef.members --root .reef-members-local/registry init
```

新建 `.reef-members-local/request.json`（`name` 不超过 80 字符，`initial_note` 不超过 4096 字符，`storage_bytes` 范围为 1 MiB 到 1 GiB，`retention_seconds` 范围为 60 到 86400）：

```json
{
  "name": "Fern",
  "initial_note": "An empty personal history with an invitation to explore.",
  "storage_bytes": 1048576,
  "retention_seconds": 3600
}
```

每条写操作都需要一个全新的 32 位小写十六进制 `--operation-id`（用同一个 ID 重试会返回原始回执，不会重复执行副作用）。将下面命令中的 `<MEMBER_ID>` 替换为 `create` 返回 JSON 中的 `result.member.member_id`：

```sh
python3 -B -m reef.members --root .reef-members-local/registry create \
  --operation-id 11111111111111111111111111111111 \
  --request .reef-members-local/request.json

python3 -B -m reef.members --root .reef-members-local/registry lookup \
  --operation-id 11111111111111111111111111111111

python3 -B -m reef.members --root .reef-members-local/registry activate \
  --operation-id 22222222222222222222222222222222 \
  --member-id <MEMBER_ID>

# 重复执行 lookup，直到 activity_state 变为 "completed"
python3 -B -m reef.members --root .reef-members-local/registry lookup \
  --operation-id 22222222222222222222222222222222

# 元数据读取不会泄露私有的 initial_note
python3 -B -m reef.members --root .reef-members-local/registry read \
  --member-id <MEMBER_ID>
```

`lookup` 退出码含义：`0` 表示已知（known），`2` 表示已拒绝（rejected），`3` 表示未知（unknown）。

此外，仓库还提供一个仅限本地文件系统的独立 Agent 命令行（`python3 -B -m reef.brains.agent --help`），配置说明见 [Reef Agent 指南](docs/reef-agent.md)。

## 进阶文档导航

以下详细文档目前为英文：

### 桌面端与运维
- [Core 服务与跨平台 Electron 桌面端](docs/desktop-service.md) — 本地与 SSH 连接、QEMU 控制台、快照与后台任务
- [Linux 桌面端发布与打包](docs/desktop-release.md) — `.deb`、AppImage、哈希校验与本地构建
- [恢复范围与可选异地备份](docs/restricted-recovery.md) — 本地导出、暂存与备份边界
- [Linux 虚拟机验收清单](docs/linux-acceptance.md) — 原生 Linux/KVM 验收流程

### 模型、账号与资源管理
- [模型连接与认证](docs/model-authentication.md) — 各家服务商预设、本地回环服务、自定义端点、超时与重试策略
- [订阅账号](docs/browser-signin.md) — Codex CLI 迁移、设备码登录与成员绑定
- [整轮账号归属与活动准入](docs/activity-admission.md) — 资源限制、消费凭证与活动中止
- [本地决策适配器与 CPU 推理](docs/local-decisions.md) — 可选的本地 Laya 决策模型部署

### 对话、记忆与自主活动
- [私聊与已选记忆](docs/private-chat.md) — 持续一对一会话与分段消息
- [混合群聊、成员管理与定向提及](docs/group-chat.md) — 群角色权限、邀请流程与 `@` 唤醒
- [成员授权的自主活动](docs/autonomous-activity.md) — 服务启动通知、唤醒/休息规则与后台调度
- [正式协作邀请](docs/collaboration.md) — 独立于普通聊天的任务要约与承诺记录
- [常规长期记忆](docs/ordinary-memory.md) 与 [成员记忆里程碑](docs/member-memory.md) — 记忆存储、召回与成员控制权

### 虚拟机栖息地（Habitats）与 Agent 循环
- [Core 凭据归属与成员 QEMU 栖息地](docs/core-habitats.md) — 凭据隔离、客机命令执行、硬件与数据盘管理
- [构建 Debian 13 amd64 客机磁盘](docs/debian-guest.md) — 镜像构建与升级说明
- [Habitat 运维操作](docs/habitat-operations.md) — 名额上限、端口迁移与版本滚动
- [Reef 自有 Agent 循环与适配器](docs/reef-agent.md) — `ReefAgentBackend`、`ACPBackend` 与独立命令行

### 架构、契约与设计历史
- [架构与依赖方向规则](docs/architecture.md)
- [接口与行为契约](docs/contracts.md)
- [开发与分支工作流](docs/development.md)
- [验证范围与历史证据说明](docs/validation.md)
- [速度与使用便捷度](docs/speed-usability-research.md) — 发出的消息立即显示、对话共用一只刷新钟、Ollama keep-alive，以及对照说明。
- [成员记忆术语表](GLOSSARY.md)
- [发布留存与溯源说明](PUBLICATION_NOTES.md)

## 项目目录结构

| 目录 | 说明 |
| --- | --- |
| `reef/capabilities/` | 能力发现、权限校验、执行与原始操作回执查询 |
| `reef/members/` | 成员持久化注册与本地首次激活 |
| `reef/memories/` | 不可变记忆修订、采纳与选择、容量保管与回执 |
| `reef/brains/` | 成员绑定的模型连接、持久化轮次、输入预算与 Agent 循环 |
| `reef/habitats/` | 独立成员 QEMU 虚拟机分配、端口映射与运行状态观测 |
| `reef/core/` | Core 编排、宿主机凭据保管、后台服务、聊天与恢复机制 |
| `desktop/` | 跨平台 Electron + React 桌面客户端（内置中英文界面） |
| `tools/` | 仓库结构检查器、测试运行器、Debian 镜像构建脚本与桌面端桥接器 |
| `docs/` | 使用指南、架构说明、契约文档、ADR 与溯源记录 |
| `experiments/` | 任务生命周期集成实验、早期历史实验与镜像辅助脚本 |
| `verification/` | 独立只读的证据审计器 |
| `tests/` | 覆盖 `reef/`、`tools/`、`experiments/` 与 `verification/` 的 `unittest` 测试套件 |

对外公开的 Python 导入路径为 `reef.capabilities`、`reef.members`、`reef.memories`、`reef.brains`、`reef.habitats` 和 `reef.core`（以及各模块对应的 `contracts`）。`_impl` 和 `_foundation` 属于内部实现。如需在虚拟环境中安装 `reef` 包，可使用 `pip install -e .`（详见 [安装说明](docs/development.md#installing-the-reef-package)）。

## 本地检查与测试

在仓库根目录使用 Python 3.11+ 运行：

```sh
# 仓库结构、Markdown 链接与模块依赖方向检查
python3 -I -B tools/verify_repository.py

# 默认离线产品测试套件（不启动虚拟机，也不调用外部模型 API）
python3 -B tools/run_tests.py
```

桌面端检查（Node.js 22+）：

```sh
cd desktop
npm ci
npm run typecheck
npm test
npm run build
```

CI 会在 Python 3.11 与 3.14 上运行仓库检查器与产品测试套件，并在 Node 22 上运行桌面端检查；每周定时任务还会执行溯源校验与完整归档测试。详见 [开发命令说明](docs/development.md#current-commands)。

## 设计历史归档

`design` 分支只读保存了 D01–D10 的完整设计讨论、原始清单与历史证据，不会合并到 `main`。如需查阅设计基线，请访问固定提交下的 [设计总览（Design Guide）](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/00_Design_Guide.md) 和 [决策登记表（Decision Register）](https://github.com/Jacblk/REEF/blob/3f675ba3b66ee49dee3c00269505ad67c2400ca8/REEF_Design_Documents/02_Decision_Register.md)。

## 参与贡献、安全反馈与开源协议

- **参与贡献：** 欢迎提交 Issue 与 Pull Request，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md) 并遵守 [社区行为准则（CODE_OF_CONDUCT.md）](CODE_OF_CONDUCT.md)。
- **安全漏洞反馈：** 如发现安全问题，请勿公开提交 Issue，请按 [SECURITY.md](SECURITY.md) 中的私密披露方式反馈。
- **开源协议：** 本项目采用 [MIT License](LICENSE) 开源；第三方开源组件声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
