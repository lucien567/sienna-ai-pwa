# 共读 MCP：Android 手机本地部署

这个服务直接使用 `server/reading.py` 和共读 SQLite 表，不需要 Windows 电脑持续运行。它只提供 MCP 接口；现有共读网页和主服务没有改动，MCP 本身不提供网页或导入界面。手机上的数据库与电脑不会自动同步。

## 安装

以下使用 Android ARM64 手机、Termux 和其中的 Debian PRoot，不需要 root。安装 Termux 后，在 Termux 执行：

```sh
pkg update && pkg upgrade
pkg install proot-distro
proot-distro install debian
proot-distro login debian
```

在 Debian 中执行（仓库私有时需先配置自己的 Git 访问权限）：

```sh
apt update && apt install -y git python3 python3-venv
cd ~
git clone https://github.com/lucien567/sienna-ai-pwa.git
cd sienna-ai-pwa
# PR 合并前使用该分支；合并后可省略下一行
git switch codex/reading-mcp
python3 -m venv .venv-reading
. .venv-reading/bin/activate
pip install --only-binary=:all: -r requirements-reading-mcp.txt
```

`--only-binary` 要求下载预编译包；若报没有匹配的 wheel，请记录手机架构、Debian 的 Python 版本和报错，不要假定原生 Termux 可直接安装。官方 MCP SDK 使用 Pydantic、cryptography、rpds-py 等原生依赖，原生 Termux 的 Android 环境未验证；PRoot 使用 Linux 用户空间，也仍需手机实测。可参考 [Termux PRoot-Distro](https://github.com/termux/proot-distro) 和 [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)。

## 准备书库

推荐把旧数据库的一份一致性备份安全地转到手机，再放在 Debian 私有目录，例如 `/root/reading-data/reading.db`。备份必须包含私人书籍和批注，勿上传公开网盘或提交 Git。不要在数据库运行时只复制 `.db` 文件而遗漏 WAL：可在原机器用 Python 的 SQLite backup API 生成一致快照，再通过可信方式传输。备份包含整个数据库，不仅仅是共读表；导入前先确认愿意把其中的私人数据放在手机。迁移不会自动同步，切换设备使用前请重新备份；切勿让两个设备通过共享文件系统同时写同一数据库。

例如，在原数据库所在电脑运行下面的命令，将两个路径替换为实际的数据库和新备份路径（备份路径必须是新文件，不要覆盖原库）：

```sh
python -c 'import sqlite3; src=sqlite3.connect("/path/to/relay.db"); dst=sqlite3.connect("/path/to/reading-backup.db"); src.backup(dst); dst.close(); src.close()'
```

将生成的备份传到手机后，在 Debian 中放到 `~/reading-data/reading.db`。在 Windows PowerShell 中也可使用 SQLite 的备份工具或相同的 Python backup API；注意按 PowerShell 的引号规则填写路径。

也可以从空库开始，在 Debian 仓库目录中导入本地书籍（先把 TXT、MD 或 EPUB 书文件放入 Debian 可读取的位置）：

```sh
mkdir -p ~/reading-data
python -c 'from server.reading import ReadingLibrary; from pathlib import Path; p=Path("/root/book.txt"); print(ReadingLibrary("/root/reading-data/reading.db").add(p.name, p.read_bytes()))'
```

把 `/root/book.txt` 替换成实际文件路径。空库导入的阅读进度初始为零；搜索沿用现有逻辑，只检索已读内容。迁移现有数据库可保留进度与批注。建议定期用 SQLite backup API 备份手机数据库；卸载 Termux 或删除 PRoot 可能同时删除其中的数据。

## 启动与连接

每次在 Termux 中进入 `proot-distro login debian`，然后执行：

```sh
cd ~/sienna-ai-pwa
. .venv-reading/bin/activate
export SIENNA_DB_PATH="$HOME/reading-data/reading.db"
export READING_MCP_TOKEN="$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
printf '%s\n' "$READING_MCP_TOKEN"
python -m server.reading_mcp
```

记下本次生成的 token，勿分享或写入仓库；每次重新执行生成命令会改变 token，需要同步更新客户端。进程须保持运行，按 Ctrl+C 停止。Android 可能回收后台进程，连接失败时返回 Termux 检查服务；可根据设备设置关闭 Termux 的电池优化。

在同一台手机的 RikkaHub Jude 中添加 MCP 服务器，选择 **Streamable HTTP**，URL 填 `http://127.0.0.1:18111/mcp`，请求头添加 `Authorization`，值填 `Bearer <刚才显示的 token>`（Bearer 与 token 之间有空格）。保存并启用工具。不同版本界面名称可能不同；若客户端不能添加请求头，不能绕过鉴权使用本服务。

服务固定监听本机回环地址，所有请求都需要 token，缺少或错误时返回 401。不要将其转发到公网或局域网；本机其他应用若获得 token 也可读取私人数据。工具返回的原文和批注可能被客户端发送给其配置的模型服务，请按自己的隐私需求选择模型。

书架、进度、目录、分段原文、跨书检索和批注读取均通过原有共读模块实现。原文读取的偏移是 Unicode 字符位置，每次最多 4000 字符；跨书搜索受现有已读进度限制。当前 MCP 不提供写工具；未来批注写入可调用现有 `ReadingLibrary.save_annotation`，并沿用其原文位置校验。
