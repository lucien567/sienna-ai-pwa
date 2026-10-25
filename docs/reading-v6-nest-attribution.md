# 共读室 V6 · NEST 来源与适配说明

本轮仅用于 Sienna × Lucien 私人、非商业自用。UI 来源为 [NEST 书架 UI](https://github.com/nonchaiovo/nest-bookshelf-ui)，原作者 nonchaiovo（Chai）；这是“基于 NEST 书架 UI 修改”的适配版本。完整许可见 [`docs/licenses/NEST-UI-LICENSE.txt`](licenses/NEST-UI-LICENSE.txt)。未经原作者书面许可，不得商用、公开部署或再分发本实现中源自 NEST 的代码与样式。

## 直接依据 NEST 复用

- `ShelfView` / `BookDetailView` 的继续阅读主卡、书封比例、详情统计和目录层级。
- `ReaderView` 的 CSS columns 实际布局分页、左右翻页位移、滚动/分页双模式，以及重排前后的文字锚点恢复算法。
- `ReaderParagraph` 的段落级稳定定位和基于原文范围的高亮渲染思路。
- `ShelfSoftEdge` / `ShelfScrollArea` 的渐变遮罩、分层模糊和端点淡出方式。
- `AnnotationSheet` / `TocDrawer` 的底部批注面板、左右抽屉、作者区分、颜色点和关闭动效。

## 为小家进行的适配

- React 状态和组件逻辑改写为现有原生 JavaScript，未引入 React 或新前端依赖。
- NEST 的 `{paraIdx, offset}` 锚点映射到小家已有的 Unicode 绝对 code-point offset，继续兼容历史进度和批注。
- 演示数据、本地存储和预置 AI 留言替换为现有 FastAPI、SQLite、Provider/Agent、SSE 和真实回复协调器。
- 双方批注增加作者、颜色、回复串及模型来源幂等键；旧批注通过 SQLite 增量迁移保留。
- 跨书关联使用同一 SQLite 中已读原文、批注、回复和真实共读对话进行按需检索，不接入心潮/OB，不注入整本书。

## 沿用小家原有实现

- 书籍导入、封面、目录检测、进度、共读开关和现有阅读会话。
- 模型线路选择、SSE、流式手动聊天、自动评论节流、失败重试和对话上下文投影。
- 私有认证、FastAPI 服务、SQLite 文件与普通聊天/记忆边界。

## 明确边界

- 未复制 NEST 仓库、Git 历史、React 运行时、示例书籍、示例 AI 内容或导入解析器。
- 手机软键盘处理依赖 `visualViewport`；不支持该 API 的旧浏览器使用 `100dvh` 回退，最终仍需真机验收。
- 自动化测试覆盖数据兼容、定位算法与事件状态；视觉手感、iOS/Android 选区及键盘仍以 Sienna 实机验收为准。
