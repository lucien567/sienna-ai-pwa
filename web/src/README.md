# 前端 JavaScript 分区

`web/app.js` 是浏览器实际执行的**生成文件**。日常修改请编辑 `web/src/` 中对应的分区文件，然后生成 `web/app.js`，并把源文件与生成文件一起提交。

## 按职责拆分

| 文件 | 负责内容 |
| --- | --- |
| `00-bootstrap.js` | 初始常量、DOM 引用、共享状态与 import |
| `10-navigation.js` | 记忆通知、滚动、页面导航 |
| `20-memory-center.js` | 记忆中心标签、列表、详情 |
| `30-settings.js` | 首页时间、线路与设置、人格成长 |
| `40-conversations.js` | 会话列表、创建与管理 |
| `50-message-rendering.js` | 语音、附件展示、气泡渲染 |
| `60-chat-history.js` | 消息历史、SSE、会话切换 |
| `70-uploads-and-push.js` | 附件上传与 Push 通知 |
| `80-events-and-startup.js` | 表单事件、点击事件、启动逻辑 |

`web/memory-ui.js` 是已经独立的、由 `app.js` import 的记忆中心辅助模块。

## 更新生成文件

在手机开发检出目录的仓库根目录中，使用已安装项目依赖的 Python 解释器执行（以下 `python3` 为示例）：

```sh
python3 scripts/build_web_app.py
```

检查生成文件是否与分区源码一致（不会写文件）：

```sh
python3 scripts/build_web_app.py --check
```

## 为什么暂时保留生成步骤？

原来的 `app.js` 是一个 ES 模块，内部函数通过共享变量协作。把它的代码**按顺序、原样拼接**，能保持原有作用域、事件绑定顺序与运行行为，避免一次大改造成难以排查的聊天或记忆问题。

这些分区文件**不是**独立的浏览器 ES 模块，不能直接在 HTML 中逐个引用；浏览器仍只加载生成的 `web/app.js` 和原先的 `web/memory-ui.js`。将来确认足够稳定后，可以分阶段引入更细粒度的模块接口，但不必为拆文件而冒险改变正在使用的功能。

**不要直接修改生成的 `web/app.js`**，否则下次构建会覆盖修改。
