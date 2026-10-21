# 小家个性化指令 · 开发分支试用说明

分支：feat/editable-personalization-no-core-injection
状态：已基于当前 main 重新适配，功能分支 GitHub Windows/Linux CI 已通过，仍待本地隔离环境验收；未合并 main。

## 变更范围

- 停止四份核心 Markdown 的常规全文注入，但原文件保留不动。
- 设置页新增全局可编辑的「个性化指令」，默认为空，最多 4,000 字符，可随时清空。
- 内容存在现有本地 SQLite 的 app_preferences 表中，不在 GitHub、浏览器 localStorage、聊天记录或 OB 中存储。
- 每次准备新一轮模型回复时读取最新值；Codex 使用 developer instructions，Claude CLI（含 --resume）使用 append-system-prompt，兼容 API 使用 system 字段。
- 基础安全与事实规则继续保留，OB 按需召回、心潮、Writer、历史与压缩机制不改。

## 本地获取与验证（PowerShell）

在本地仓库根目录：

1. git status --short
2. git fetch origin
3. 在隔离 worktree 中签出 origin/feat/editable-personalization-no-core-injection；不要切换正在服务 8787 的正式目录
   如果分支此前已建在本地，改用 git switch feat/editable-personalization-no-core-injection。
4. python scripts/build_web_app.py --check
5. python -m unittest server.test_personalization server.test_replies server.test_main
6. 可选：python -m unittest discover -s server -p "test_*.py"
7. 只在隔离测试环境启动该分支，使用独立测试数据库、上传目录和登录密钥，避免使用正式记忆服务配置。先确认正式 8787 不被占用或误停，测试不要求启动第二个正式小家。

切换前请先保存未提交的本地修改；不要强制覆盖。隔离测试时不要打开正式 SQLite 数据库，不要复制真实 Token 或密钥；只读核验正式数据无需修改它。

## 手工验收

1. 设置页出现「个性化指令」输入框，首次留空；保存、刷新后内容仍在。
2. 在 A 窗保存偏好，在 B 窗也生效；修改偏好后 A 窗下一条回复使用新值。
3. 各 Provider 可正常回复，Claude CLI 续聊依然接收到新偏好。
4. OB 相关话题仍可召回；四份核心文档不再以 home_file 全文注入。
5. 清空后聊天正常，指令不会变成用户聊天记录或 OB 长期记忆。
6. PWA 缓存版本已更新为 sienna-ai-v51；如果仍是旧界面，先刷新并检查 Service Worker，不要删除数据库。

## 回退与合并

没有合并 main。试用中如有异常，停止服务并在保留本地改动前提下切回 main，按原方式重启。四份原文件没修改；SQLite 新表留着不影响旧代码。用户本地测试通过后，再独立决定是否合并开发分支到 main。

此开发分支的提交不能证明 Windows 生产环境已经部署或实机测试通过。
