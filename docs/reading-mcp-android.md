# Android 手机本地共读与 MCP

手机在 Termux 内运行旧小家的原有网页和 FastAPI 服务，以及独立 MCP 服务；两者使用同一个本地 SQLite 数据库，不需要电脑持续开机。网页包括原有书架、导入、目录、阅读进度、批注与共读对话，不重新设计界面。

## 安装

以下针对 ARM64 Android 手机，使用 [Termux PRoot-Distro](https://github.com/termux/proot-distro) 在手机内运行 Debian，不需要 root。在 Termux 执行：

```sh
pkg update && pkg upgrade
pkg install proot-distro
proot-distro install debian
proot-distro login debian
```

在 Debian 中执行（私有仓库需先配置 Git 访问权限）：

```sh
apt update && apt install -y git nano python3 python3-venv
cd ~
git clone https://github.com/lucien567/sienna-ai-pwa.git
cd sienna-ai-pwa
# PR 合并前使用该分支；合并后从 main 安装时省略此行
git switch codex/reading-mcp
python3 -m venv .venv-reading
.venv-reading/bin/python -m pip install --no-deps http-ece==1.2.1
.venv-reading/bin/python -m pip install --only-binary=:all: -r requirements.txt -r requirements-reading-mcp.txt
```

使用新版 Debian 和 Python；`http-ece` 是纯 Python 包，PyPI 仅提供源码包，先单独安装；其余依赖使用 `--only-binary` 要求预编译包，避免在手机上编译原生扩展。官方 MCP SDK 和原网页服务依赖 Pydantic、Pillow、cryptography、rpds-py 等原生扩展：Python 3.11 的 ARM64 wheel 检查未找到项目要求的 Pillow 13。原生 Termux 环境及 PRoot 的完整安装尚需手机实测。安装失败时保留错误信息及 `python3 --version`、`uname -m` 的输出。

## 本地配置

在 Debian 中创建私有配置目录：

```sh
mkdir -p ~/.config/sienna-reading ~/reading-data
chmod 700 ~/.config/sienna-reading ~/reading-data
umask 077
nano ~/.config/sienna-reading/config
```

写入下面三行，将两个占位值分别替换成独立的随机密码，每个至少 32 个 ASCII 字符。可以运行 `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'` 两次生成：

```sh
SIENNA_DB_PATH="$HOME/reading-data/reading.db"
RELAY_SECRET='替换成网页家门密码'
READING_MCP_TOKEN='替换成独立的 MCP token'
```

保存后执行 `chmod 600 ~/.config/sienna-reading/config`。这是供 shell 读取的文件，密码只使用生成的 ASCII 字符，不要提交或分享。配置、数据库与代码目录分开；服务通过同一个 `SIENNA_DB_PATH` 读取和写入。

## 准备书库

可直接在网页中导入 TXT、Markdown 或 EPUB，从空库开始。要迁移旧书架和批注，请在原机器使用 SQLite backup API 制作一致性快照，再通过可信方式传到手机的 `~/reading-data/reading.db`。运行中的数据库不要仅复制 `.db` 而遗漏 WAL。备份包含整个小家数据库，也可能包含私人聊天，请妥善保管：

```sh
python -c 'import sqlite3; src=sqlite3.connect("/path/to/relay.db"); dst=sqlite3.connect("/path/to/new-backup.db"); src.backup(dst); dst.close(); src.close()'
```

替换为实际路径，备份目标使用新文件，不覆盖原库。手机与电脑的数据库不会自动同步；切换设备前请再次备份，不要让两个设备通过共享文件系统同时写同一个库。卸载 Termux 或删除 PRoot 也会删除其中的数据，请定期备份。

## 启动、使用和停止

进入 Termux 后运行 `proot-distro login debian`，在 Debian 中执行：

```sh
cd ~/sienna-ai-pwa
sh scripts/start-reading-mobile.sh
```

在**同一台手机**的浏览器打开 **http://127.0.0.1:8787/#/reading**，输入配置中的 `RELAY_SECRET` 登录。若首次登录后回到小家首页，点击「共读」即可进入书架；这里可以导入书籍、阅读和管理批注。共读对话需要在「设置 → 连接与服务 → 对话模型」中配置可从手机访问的 OpenAI Compatible 或 Anthropic Compatible 服务，并选择该模型；API 服务可能需要联网及对应密钥。电脑上的 Codex/Claude CLI 或心潮念不会自动迁移到手机。网页不依赖 Jude，后续可另行验证 Jude WebView。

在同一台手机的 RikkaHub Jude 中添加 MCP 服务器：选择 **Streamable HTTP**，URL 为 `http://127.0.0.1:18111/mcp`，添加请求头 `Authorization`，值为 `Bearer <配置中的 READING_MCP_TOKEN>`。不同版本界面名称可能不同。MCP 可读取书架、进度、目录、原文、跨书检索和批注，也可作为 Lucien 写入批注；写入时原文与字符偏移必须一致，沿用旧共读模块的校验。原文读取每次最多 4000 字符；跨书检索只搜索已读内容。

服务只监听本机，网页和 MCP 分别使用家门密码与 token。不要将端口转发到公网或局域网；本机其他应用若取得 token 也能访问私人数据。客户端向模型发送的原文、批注和对话可能离开手机，请按隐私需要选择模型服务。

停止两个服务：

```sh
cd ~/sienna-ai-pwa
sh scripts/stop-reading-mobile.sh
```

日志位于 `~/.local/state/sienna-reading/`。启动失败时请查看 `web.log` 和 `mcp.log`；Android 可能回收后台进程，必要时在系统设置中关闭 Termux 的电池优化。停止脚本只结束它记录且命令行仍匹配的服务进程。模型连接等小家配置保存在仓库 `backend/` 下的本地忽略文件中，请一并安全备份；更新遇到可能覆盖忽略文件的情况会停止。

## 更新已合并的代码

更新不会删除数据库、书籍、批注或上述配置，也不会自动重启服务。先确保不在使用共读，然后在 Debian 中执行：

```sh
cd ~/sienna-ai-pwa
sh scripts/stop-reading-mobile.sh
git switch main  # 仅从 PR 测试分支切回时需要；确认 PR 已合并
sh scripts/update-reading-mobile.sh
sh scripts/start-reading-mobile.sh
```

更新脚本仅在 `main` 且没有未提交的已跟踪代码修改时获取 `origin/main`，执行禁止覆盖忽略文件的快进合并，再安装两份依赖；分支分叉、文件冲突或安装失败时停止并显示错误。请不要将用户数据放进受 Git 跟踪的代码文件。若依赖安装失败，代码可能已经更新，请解决安装问题后重新运行更新脚本，再启动。
