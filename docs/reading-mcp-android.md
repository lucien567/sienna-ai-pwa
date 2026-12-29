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

ChatGPT 订阅直连渠道另见 [SIWC 授权与安装](siwc-channel.md)。它使用独立 OAuth 授权，不复用 Codex 凭证，也不会自动切换现有模型任务。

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


## 开发工作间

手机首页的「开发工作间」使用 Codex App Server，与 Termux 原生 Codex 共用实际的
`/data/data/com.termux/files/home/sienna-home-dev` Git 工作树。手机启动脚本从
Termux 安装路径推导该目录。路径有变化时，在服务的私有 `config` 里设置
`WORKROOM_PROJECT_ROOT` 为实际 `sienna-home-dev` 的绝对路径。正式运行检出、
预览和数据目录各自隔离。开始新任务前获取最新的 `origin/main`，并检查分支和本地修改。

新会话可选择「官方账号」或「第三方 Responses API」。官方账号使用 Termux 已登录的
Codex 配置。选择第三方渠道后，填写 API 地址和密钥，点击「保存并获取模型」，
再选择模型和思考强度。地址示例为 `https://provider.example/v1`，服务需提供
`/v1/models` 和 `/v1/responses`。已有密钥可以留空沿用，更换地址时需重新填写。
连接保存在手机服务私有数据目录，供该渠道的所有工作间会话使用。此前通过
`WORKROOM_RESPONSES_BASE_URL` 和 `WORKROOM_RESPONSES_API_KEY` 配置的连接可继续读取，
直到在网页保存新配置。

在 Termux 中，模型获取和 Codex 请求会将 Termux CA 证书包加入信任链。自定义
CA 可通过手机服务私有 `config` 的 `CODEX_CA_CERTIFICATE` 指定 PEM 文件。
已有 Codex 会话可在原渠道切换模型和思考强度。此前的 Pi 会话仍可查阅对话和图片。

开发工具从每轮的工具开关启用。Codex 的可写沙箱根为当前工作树，原生 Shell 保持关闭。
命令通过工作间逐条审批，以手机上 Termux 的普通权限执行。内置静态 HTML 预览隔离脚本
和外部网络。

Git 面板的提交、推送和新建草稿 PR 要分别操作。推送与 PR 需要开发进程具有
对应 GitHub 仓库的授权。小家会保留已有 Git 配置，不要求把凭据填入网页。

手机启动脚本会在 Termux 的 `~/.config/gh` 存在时将它作为 `GH_CONFIG_DIR` 传给
Debian 中受控的 `gh`/Git 子进程，不会复制令牌，也不会开放整个 Termux HOME。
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

「版本与更新」的一键更新依次获取并部署最新 main、快进同步默认开发工作区、核对可清理的分支。已核验的步骤可跳过。有分支可清理时，服务会保存清单并等待确认，确认后重新校验 GitHub 和本地状态。管理服务重启后从已保存的步骤继续，删除中断时可重新核对清单。各步骤也可单独执行。独立的「合并 PR」要求已验收、可合并且提交与确认时一致。

部署保留数据库备份、健康检查和回退机制；同步保护未提交改动与独立提交。清理要求正式服务健康，运行版本和开发工作区都对应 GitHub main。它仅处理同仓库已经合并的分支，保留被工作树占用、有开放 PR 或状态变更的分支。远程删除校验确认过的提交。

前端构建与安装的 PWA 缓存使用同一个内容版本。部署后可在「版本与更新」核对当前页面与后端是否一致。已有旧版页面时，等聊天和任务结束后刷新一次，后续可使用页面里的「刷新并加载新版」。刷新只更新网页资源，手机上的私人数据保留。
已运行支持自更新的版本管理服务时，部署会先确认网页健康并写入部署结果，再原位重新加载有变更的管理服务。版本与更新页面会显示管理服务的更新结果。首次从旧版迁移时，需要在 Termux 手动重启旧管理进程一次，才能启用自更新。如果网页随旧进程退出，按上面的独立启动命令恢复。
