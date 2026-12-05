# Android 本机小家与共读 MCP

手机在 Termux 的 Debian PRoot 中运行原有 FastAPI、PWA 和共读 MCP。网页和共读 MCP 共用 SQLite。后端从独立的 PRoot 会话启动，聊天可以直接选兼容 API 模型；Codex App Server 仍是可选渠道。

## 安装

在 Termux 安装支持 `login --detach` 的 PRoot-Distro，并准备 Debian：

```sh
pkg install proot-distro
proot-distro install debian
proot-distro login debian
```

在 Debian 中用已有的 GitHub 授权检出正式基线 `main`：

```sh
apt update && apt install -y git python3 python3-venv util-linux
cd ~
git clone --branch main https://github.com/lucien567/sienna-ai-pwa.git
cd sienna-ai-pwa
python3 -m venv .venv-reading
.venv-reading/bin/python -m pip install --no-deps http-ece==1.2.1
.venv-reading/bin/python -m pip install --only-binary=:all: -r requirements.txt -r requirements-reading-mcp.txt
```

使用 ARM64 Debian 与 Python 3.13。其余依赖使用预编译包，`http-ece` 是须单独从源码构建的纯 Python 包。

## 启动和访问

退出到 Termux，运行：

```sh
proot-distro login --detach debian -- sh /root/sienna-ai-pwa/scripts/start-mobile-manager.sh
proot-distro login --detach debian -- sh /root/sienna-ai-pwa/scripts/start-reading-mobile.sh
```

在同一台手机浏览器打开 **http://127.0.0.1:18788/**。手机本地网页通过回环和同源请求校验直接进入聊天，无需密码或登录 Cookie。首次使用时，在「设置 → 连接与服务 → 对话模型」里配置 OpenAI Compatible 或 Anthropic Compatible 连接，选择或手填模型 ID，保存后切换到这个模型。可选的 Codex 渠道会在 Debian 找到原生 Termux Codex 时复用 Termux 已登录的配置。非标准安装可在下述配置文件中设置 `CODEX_BIN` 和 `CODEX_HOME`。Claude Code CLI 采用当前 Debian 服务环境中的 `PATH` 或 `CLAUDE_BIN`，并检查自身登录状态。

安装 PWA 时，请从这个新地址添加到主屏幕。端口独立，Manifest 有固定应用 ID，离线缓存也使用自己的命名空间。旧地址上的应用或浏览器数据无需清理。

网页和 MCP 只监听手机本机。网页后端检查连接来源、Host 和跨站请求，再验证会话或内部令牌。这个模式用于信任同一手机上应用的个人部署。请直接用 127.0.0.1 访问，不要加反向代理、端口转发或公网入口。这是当前正式运行环境；不要将旧电脑部署或公网转发说明用于该手机本机模式。

## 持久化与共读

默认在 Debian 的 `~/.local/share/sienna-home/` 保存：

| 路径 | 内容 |
| --- | --- |
| `data/relay.db` | 聊天、摘要、书架和批注等 SQLite 数据 |
| `data/provider-settings.json` | 服务商、模型及 Key |
| `data/tts-settings.json` 和 `data/voice-tags.json` | 语音设置和标签 |
| `data/uploads/` | 图片、附件及头像 |
| `run/` | 网页、MCP 和监督进程日志 |
| `relay-secret` 和 `reading-mcp-token` | 内部网页签名密钥与共读 MCP 令牌 |

首次启动从空库开始。启动脚本会生成内部令牌，之后重用。需要调整运行环境时，可在该目录下创建私有的 shell 文件 `config`，例如为可选 Codex 配置 `CODEX_HOME`。如设置了 `SIENNA_MOBILE_HOME`，启动、停止及更新应使用同一个值。不要把数据目录放入共享存储或提交到 Git。

若在同一台手机使用 Jude，将 Streamable HTTP MCP 地址设为 `http://127.0.0.1:18111/mcp`，请求头使用 `Authorization: Bearer <reading-mcp-token>`。共读网页可独立使用。

## 停止、重启和更新

从 Termux 停止两个服务：

```sh
proot-distro login debian -- sh /root/sienna-ai-pwa/scripts/stop-reading-mobile.sh
```

再执行启动命令即可重启。停止和更新均保留数据。Android 可能停止后台应用，手机重启后可以再次运行启动命令。启动异常可检查 `run/supervisor.log`、`run/web.log` 和 `run/mcp.log`。

正式变更进入 `main` 后，先停服务，从 Debian 仓库目录执行 `git switch main`，再运行 `sh scripts/update-reading-mobile.sh`。更新沿用禁止覆盖忽略文件的快进方式，安装依赖后由使用者重新启动服务。数据库和配置位于检出目录之外。


## Termux 独立 Pi

已安装 Pi 和小家的 Debian 环境，并且 Termux 有 `python3` 后，从小家的 Termux 开发检出目录运行：

```sh
sh scripts/start-termux-pi.sh
```

如果小家检出在 `~/sienna-ai-pwa`，可在 Termux 的 `~/.bashrc` 中加入下面一行。
Bash 会用小家的独立入口处理 `pi`。如已有旧的 `pi()` 定义，替换那段定义即可。

```sh
[ ! -r "$HOME/sienna-ai-pwa/scripts/termux-pi-shortcut.sh" ] || . "$HOME/sienna-ai-pwa/scripts/termux-pi-shortcut.sh"
```

重新打开 Bash 后，在任意目录输入 `pi`，也可以使用 `pi --resume` 等原生参数。

也可以从任意目录通过脚本的绝对路径启动，例如
`sh "$HOME/sienna-ai-pwa/scripts/start-termux-pi.sh"`。Pi 默认进入脚本所在的小家开发检出目录。

启动器直接读取小家保存的兼容 API 连接与模型，通过仅绑定本机的临时转发传递请求。
Pi 在 Termux 中运行，Debian 只运行转发进程。网页和版本管理服务停机时也可以启动 Pi。
API Key 只在转发进程中使用。Pi 继续使用原生的 `/model`、`/thinking`、
`/new`、`/resume` 和 `/compact`。服务商和模型支持的推理档位可能不同。
同一 API 类型下，优先选择小家当前启用的配置。连接变更后重新启动 Pi 即可读取最新配置。
也可以给脚本传入 Pi 参数，例如 `--continue`、`--resume` 或 `--list-models`。

独立会话保存在 Termux 的 `~/.local/share/sienna-pi-terminal/sessions/`。
小家网页工作间仍使用自己的会话与工具权限。Termux 入口可以读写项目文件、执行命令，
并使用 Termux 已有的 Git、GitHub CLI 登录和 SSH 配置。新任务按仓库规则从最新
`origin/main` 建临时分支，先提交 PR，再按授权部署。该入口使用所选 API 服务商的账号和额度。

小家离线时，也可以在独立 Pi 中检查和修复开发检出目录。需要恢复正式服务时，
在 Pi 的命令工具或 Termux 中运行已有的启动命令：

```sh
proot-distro login --detach debian -- sh /root/sienna-ai-pwa/scripts/start-mobile-manager.sh
proot-distro login --detach debian -- sh /root/sienna-ai-pwa/scripts/start-reading-mobile.sh
```

正式运行目录与开发检出目录分开，修复提交仍走现有的验收和部署流程。

## 开发工作间

手机首页的「开发工作间」使用每个项目自己的开发会话。默认项目目录是 Debian 的
`~/.local/share/sienna-home/projects/`，其直接子目录会显示在项目选择器中。
把需要编辑的仓库检出到其中一个子目录。可以用私有的 `config` 文件设置
`WORKROOM_PROJECTS_ROOT` 来更换这个目录。正式运行的代码、模型配置和数据
应保持在项目目录之外。

在 Termux 安装官方 Pi Coding Agent。需要 Node.js 22.19 或更高版本：

```sh
npm install --prefix "$HOME/.local/share/sienna-pi" @earendil-works/pi-coding-agent@1.7.0
```

重新启动小家，Pi 会读取小家已保存的兼容 API 模型配置。若安装在别处，
可在小家的私有配置文件里设置 `PI_BIN`。Codex 可使用之前登录的 Termux
配置。工作间的任务、会话和工具日志单独保存。

可在手机服务的本机 `config` 中设置 `WORKROOM_PROJECT_ROOT`，指定
`WORKROOM_PROJECTS_ROOT` 下一个实际项目目录的绝对路径。重启网页服务后，
Codex 和 Pi 新会话会默认选中该项目，已有会话沿用各自的项目。开始新任务前，
获取最新的 `origin/main` 并检查项目分支和本地修改。

开发工具需在每轮任务中主动启用。Pi 的文件工具限定于当前项目，命令会显示
原文并要求逐条确认。Codex 的可写沙箱根为当前项目，原生 Shell 保持关闭；
命令仍通过工作间逐条审批。批准的命令以手机上 Termux 的普通权限执行，只批准你
理解和信任的命令。内置网页预览用于静态 HTML，隔离脚本和外部网络。

Git 面板的提交、推送和新建草稿 PR 要分别操作。推送与 PR 需要开发进程具有
对应 GitHub 仓库的授权。小家会保留已有 Git 配置，不要求把凭据填入网页。

手机启动脚本会在 Termux 的 `~/.config/gh` 存在时将它作为 `GH_CONFIG_DIR` 传给
Debian 中受控的 `gh`/Git 子进程，不会复制令牌，也不会开放整个 Termux HOME。
Codex CLI 和 Pi 可在本轮勾选工具后写入当前项目；Codex 写沙箱的可写根仅为当前项目。
Shell 仍须逐条批准，网络/GitHub 写入也只在批准的命令或确认的 Git 面板操作中进行。
若授权检查失败，请回到 Termux 执行
`gh auth login --hostname github.com --web`，按提示完成授权并重启小家；不要在网页粘贴令牌。

如 FastAPI 停止，可从 Termux 用独立启动命令重新启动：
`proot-distro login --detach debian -- sh /root/sienna-ai-pwa/scripts/start-reading-mobile.sh`。

版本管理由独立的 Debian 管理进程运行，仅监听 `127.0.0.1:18789`，FastAPI 重启不会中断部署任务。按上面的命令单独启动管理进程；停止/重启网页服务不会停止它。若只需应急启动网页，可单独运行第二条命令，无需管理进程。管理状态、任务记录和令牌在 `run/`，令牌权限为 0600。设置页可检查分支/PR、查看版本和部署记录；部署或回退前会要求确认。每次切换代码前会在 `data/deploy-backups/` 创建独立 SQLite 备份（最多保留 5 份，优先保留最近的有效备份），不会把正式数据目录放入代码工作树。历史记录继续显示，回退入口仅对仍有有效备份的切换前版本开放。

版本管理返回 503 时，先检查管理进程是否在线。正式部署后重启管理进程时，
管理进程所在的 PRoot 会话可能同时带走它启动的网页服务。确认网页离线后，
从 Termux 使用上面的独立网页启动命令恢复。

开发工作间可预览本地项目；设置页可预览选定分支或 PR。预览按需分配独立 loopback 端口，使用单独代码工作树、空数据库及隔离的模型配置/上传目录，不读取正式服务密钥。预览工具栏可返回开发会话、继续修改、刷新、确认部署或关闭预览；闲置约 30 分钟会自动停止。原有静态 HTML 预览仍可使用。部署/回退失败时管理进程尝试恢复此前代码与对应数据库备份；若自动恢复无法确认，会显示应急恢复提示，不会把任务标记为成功。

版本与更新支持原生「合并 PR」「部署最新 main」「同步开发工作区」和「清理已合并分支」。
合并要求 GitHub 确认 PR 可合并，且提交与用户确认的一致；不会自动部署。部署仍复用原有备份、重启和健康检查。同步仅作用于 WORKROOM_PROJECT_ROOT 配置的默认项目，只允许快进，保留未提交修改和独立提交。清理时选择历史中已合并的 PR，仅删除该 PR 同仓库、已包含于 main 的本地和远程分支，要求正式服务健康且两处均已同步；远程分支提交变化时拒绝删除。不自动清理其他项目或工作树。
首次部署引入这些新接口的版本后，需要重新启动独立管理进程，使其加载新版代码；必要时再恢复网页服务。
