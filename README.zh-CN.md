# Turtleneck ·  터틀넥

<p align="center">
  <img src="assets/turtleneck.png" width="180" alt="Turtleneck 吉祥物">
</p>

<p align="center">
  <strong>收集课程资料，分段学习，像考试一样练习。</strong><br>
  面向 Codex、Gemini CLI 和 Antigravity CLI 的本地优先大学学习工具。
</p>

<p align="center"><small>搜索：Turtleneck AI Skill · 터틀넥 스킬 · Codex Skill · Claude Code Skill · Gemini Skill · Moodle study assistant</small></p>

<p align="center">
  <a href="README.md">한국어</a> ·
  <a href="README.en.md">English</a> ·
  简体中文
</p>

## 支持开发者

如果 Turtleneck 对你有帮助，可以在 [GitHub Sponsors 支持开发者](https://github.com/sponsors/K-Lunatic)。
可以选择适合自己的档位：物理治疗、咖啡或啤酒都很感谢。支持完全自愿，不会解锁或限制功能。

## 功能

Turtleneck 会在运行它的电脑上整理作业、通知、课程视频、课程文件、课表和学习记录。它会把可读取的资料拆成小段交给当前 AI，并打开本地网页试卷，而不是把聊天窗口当作考试页面。

- 同步 KKU TLS 的课程、活动、通知、作业、讲座和可下载文件。
- 连接 Everytime，读取课表、课程评价、论坛和考场信息。
- 根据课程文件制作学习资料和题目候选。
- 打开本地考试页面，保存答题记录，评分并复习薄弱部分。
- 密码只保存到 macOS Keychain 或 Windows 受保护存储中；密码、Cookie 和原始课程文件不会放入仓库。

## 快速开始

在 GitHub 搜索 `Turtleneck AI Skill` 或 `터틀넥 스킬` 即可找到项目。仓库提供 Codex、Claude Code、
Gemini CLI 和 Antigravity CLI 的安装路径。先检测环境，确认官方命令后再加 `--apply`：

```bash
python3 skills/university-agent/scripts/install_turtleneck.py
python3 skills/university-agent/scripts/install_turtleneck.py --apply
```

不需要安装 Git。如果电脑没有 Git，请在仓库页面选择 **Code → Download ZIP**，解压后运行同一个脚本。
安装器会使用这个本地目录；如果只有脚本，则先解析公开 `turtleneck` 分支的当前提交，再下载固定到该 SHA 的 ZIP 到临时目录，检查大小和路径后安装，完成后立即删除。
安装过程中不会读取学校账号、密码或 Cookie。

### 公开 marketplace 状态

当前软件包已经准备好兼容 marketplace 的格式，但因为 Turtleneck 会访问大学 TLS、Everytime
等第三方端点，而我们尚未确认发布者拥有重新分发这些端点的权利，公开提交暂缓。用户有权访问
自己的账号，不等于发布者有权公开分发该集成。在获得授权前，不会声称插件已经公开上架。

明确安装成功后，Turtleneck 可能只提示一次“如果有帮助，请在 GitHub 点一颗星”。完全自愿，不影响功能或支持。

要求：macOS 或 Windows 上的本地 Codex、Gemini CLI 或 Antigravity CLI 环境；源码安装需要 Python 3.10 或更高版本。没有 Python 的电脑可以从 GitHub Releases 下载未签名的 `turtleneck-macos-x64-unsigned` 或 `turtleneck-windows-x64-unsigned` 免安装包。运行前请先核对校验和，操作系统可能显示安全警告。

使用免安装包时，解压后运行 macOS 的 `turtleneck` 或 Windows 的 `turtleneck.exe`。插件仍按 Codex、Claude Code 等宿主的正常安装命令注册；免安装包只提供本地运行器和 Python 运行时。请参阅[发布策略](RELEASE.md)和[变更记录](CHANGELOG.md)。

### 为什么会出现安全警告

公开发布的免安装包目前是**未签名**的，因为还没有使用 Apple Developer 证书或 Windows 代码签名证书打包。因此 macOS Gatekeeper 可能提示开发者无法验证，Windows SmartScreen 可能阻止首次运行。这不是缺少 Python 的错误，而是操作系统无法验证发布者签名。

运行前请确认文件来自官方 GitHub Release，并将 `.sha256` 文件中的校验和与发布页面的校验和进行比较。如果校验和不一致或来源不明，请停止运行，不要忽略警告。未签名并不代表文件自动安全。

### Codex

```bash
codex plugin marketplace add K-Lunatic/Turtleneck --ref turtleneck
codex plugin add university-agent@turtleneck
```

新建 Codex 对话后调用：

```text
$turtleneck
```

首次使用不需要再输入 setup 命令，也不需要手动复制技能文件夹。Turtleneck 会先读取本机状态，只有缺少某项连接时才打开一次性的本地连接表单；已有的学校和 Everytime 缓存会继续复用。

### Claude Code

```bash
claude plugin marketplace add K-Lunatic/Turtleneck
claude plugin install university-agent@turtleneck
```

在新的 Claude Code 对话中调用 `/university-agent:turtleneck`。

### Gemini CLI

不要连接整个仓库，请直接安装技能目录：

```bash
gemini skills install https://github.com/K-Lunatic/Turtleneck.git \
  --path skills/university-agent --scope user
gemini skills list --all
```

测试本地检出版本时，在仓库根目录运行 `gemini skills link "$PWD/skills/university-agent" --scope workspace`。没有本地文件和命令权限的 Gemini 网页会话不能使用学校登录、同步或本地试卷。详见 [Gemini 执行指南](skills/university-agent/references/gemini.md)。

首次使用时会打开本地连接表单。TLS 和 Everytime 的账号信息只应在官方浏览器登录流程中输入，不要通过聊天发送密码。

## 本地优先与隐私

本项目主要在 macOS 和 Windows 桌面本地运行。移动端也通过运行在用户电脑上的 ChatGPT Actions 网关作为正式的可选路径支持；它不是独立的移动应用，也不提供设备之间的数据库自动同步。网关只是单台电脑的辅助功能，不是面向全校的公共服务。账号密码、会话 Cookie、OAuth 密钥、个人课程 ID、原始文件、数据库和学习包不会提交到仓库。请仅使用自己有权访问的账号和资料，并遵守学校及 Everytime 的使用政策。

在支持插件生命周期 hook 的宿主上，Turtleneck 注册轻量的 `SessionStart`、`UserPromptSubmit` 和 `PreToolUse` hook。它们注入运行契约，并在工具执行前拒绝带有密码/会话秘密的参数或未经确认的远程写入；不会在每条消息时打开登录窗口或启动完整同步。没有 hook 的宿主仍由可执行运行器执行同样的检查。触发时机和不同宿主的行为见[自动运行说明](docs/HOST_AUTOMATION.md)。

### 移动端 Actions

移动端 Actions 支持课程、作业、讲座、通知和待办查询，同步状态、断开连接、作业进度，以及基于 `.tpack` 的网页试卷。桌面网关和 HTTPS 隧道必须保持运行。移动端不提供原始文件下载、课程资料正文读取、Everytime 或本地 Codex 学习会话，也不会接收密码、Cookie 或原始文件。配置 Custom GPT 的 OAuth/Actions 后，需要使用目标账号实际确认一次往返连接，再依赖移动端功能。

安全问题请按照 [SECURITY.md](SECURITY.md) 进行私下报告，不要发布到公开 Issue。

## XERJ Corpus Hub

Turtleneck 已被收录为 [XERJ Corpus Hub](https://hub.xerj.org/contributors/K-Lunatic) 的公开语料库。被选中的参考版本是 [`49615b7`](https://github.com/K-Lunatic/Turtleneck/commit/49615b7700f66ccfeef1546c181845528943eacf)，提交说明为 `feat: add lecture media and activity support`，遵循本仓库的 MIT 许可证。

## 其他 Coursemos/Moodle 学校

对于标准 Moodle 站点，Turtleneck 会先从 `/my/` 或 `/course/index.php` 读取当前账号的课程，再读取可见的主题和 `/mod/.../view.php?id=...` 活动。未知活动类型也会保留在本地目录中。SSO、视频播放器、下载、提交状态、自主课程管理和写入操作因学校而异，只在确认过的学校配置中启用；不会在其他学校猜测 KKU 专用的 `/local/ubion`、`/local/ubeclass` 或 `/local/ubdoc` 路径。

基本 Moodle 和 Canvas 连接可以直接使用。用户正常完成只读使用后，可以导出本地迁移报告，帮助优化其他学校的适配模块：

```bash
python3 skills/university-agent/scripts/moodle_migration.py \
  --base-url https://lms.example.ac.kr \
  --account-alias main \
  --output ~/Downloads/turtleneck-moodle-migration.json
```

报告只保留学校主机、活动类型、数量和请求量，不包含课程名称与 ID、原始页面、文件、密码、Cookie 或会话。可以将报告附在[功能建议](https://github.com/K-Lunatic/Turtleneck/issues)中，我们会据此提出模块、加入无敏感信息的 fixture、测量流量并逐校优化。公开 Issue 是默认贡献方式；学校工作人员需要保密协作时再使用私下联系方式。

我们计划直接联系各大学，在获得许可的只读环境中验证 LMS，并逐校优化适配模块。公开机构列表只用于寻找候选学校，并不代表当前兼容或获得学校授权。验证门槛和发布规则请参阅[大学协作与优化路线图](docs/UNIVERSITY_COLLABORATION_PLAN.md)。

## 文档

- [技能说明](skills/university-agent/SKILL.md)
- [学习、考试与评分契约](skills/university-agent/references/study.md)
- [通用数据模型](skills/university-agent/references/data-model.md)
- [TLS 提供者契约](skills/university-agent/references/provider-contract.md)
- [Claude Code 指南](skills/university-agent/references/claude-code.md)

## 许可证

MIT，详见 [LICENSE](LICENSE)。
