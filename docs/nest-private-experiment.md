# NEST 书架 × 小家 · 私人接入实验（只读第 1 阶段）

日期：2026-10-24。**仅用于 Sienna 的私人非商业测试，禁止公开发布或演示为自有原创。**

## 为什么先做只读实验

我们希望检验 NEST 原版书架、阅读器、沉浸式翻页、设置、抽屉等“丝滑手感”，不在第一步就替换正在使用的共读室。小家的真正后端仍是 FastAPI + SQLite，端口仍是 8787。

### 当前可用

- **受保护的独立入口**：登录小家之后访问 `/relay/app/nest-experiment`；不新增端口，不替换原共读室的导航和界面。
- **原版阅读 UI**：使用 NEST 自带的独立 `index.html` 以及 React、样式和动画；原始文件保存在 `private_vendor/nest/`，完整 `LICENSE` 和 `THIRD_PARTY_NOTICES.md` 一并保留。
- **真实书库读取**：使用原有 `/relay/app/reading/books`、`/{id}`、`/{id}/annotations` 只读 API；将整本正文、目录和同段落内批注转换为 NEST 所需结构；Unicode 字符偏移与 UTF-16 高亮索引分别转换。
- **阅读预览**：每次加载最多前 20 本实际书籍，不显示虚构示例书籍；书页的阅读设置与翻页体验保留 NEST 原版实现。首次打开单本书，尝试以小家现有阅读位置初始化 NEST 的文字锚点。
- **作者署名**：页面保留 NEST UI © nonchaiovo 及原项目链接。

### 当前明确没有接入

- **不写回 SQLite**：这个版本不会同步 NEST 内的批注、评论、高亮颜色、导入、删除、重命名、阅读状态或阅读进度。相关修改会弹出只读提醒。NEST 的本地阅读设置/浏览位置可能在浏览器中独立保存，但不作为小家原有记录。
- **没有在 NEST 页面里接入 Lucien 的实时聊天和主动评论**。真实共读仍请使用小家原来的共读室；后续在明确对应的阅读位置、会话路由和持久化契约后再接入。
- 跨段落的原有批注不会被冒险映射到错误位置（当前只渲染单段落范围）；原共读室的笔记不会丢失。
- 本实验不提供独立的完整 NEST 安装包、公开访问页面或商业功能。

## 为什么静态文件不放 web/

小家的根静态目录 `web/` 允许无登录访问，即使使用 Tailscale Funnel，也不能把受许可限制的 NEST 代码放在这个公开路径下。因此原版 HTML、可编辑源码及许可证全部放在 `private_vendor/nest/`。FastAPI 在 `/relay/app/nest-experiment` 身份验证后动态读取原版 HTML，附加独立桥接脚本，必要时只做一次性的内存替换，原文件不修改。JS 桥接资源也只经认证接口返回，响应强制 `Cache-Control: private, no-store` 与 `X-Robots-Tag: noindex`。

注意：此做法是访问控制与私人测试边界，**不是授权公共在线提供 NEST**。使用范围仍应以原作者许可证为准；如未来超出个人非商业使用，应先取得作者书面许可。

## 本地体验（不要直接合并 main）

1. 在 `D:\Codex\sienna-ai-pwa` 确认没有尚未提交的个人更改。
2. `git fetch origin`，切换到实验分支 `experiment/nest-private-reader-20261024`。
3. 用已有的启动方式重启原来的 **8787**，先正常登录小家。
4. 在**同一个浏览器**打开 `http://127.0.0.1:8787/relay/app/nest-experiment`；手机则使用你原本私人访问的同一域名，再加上 `/relay/app/nest-experiment`。
5. 体验书架、书籍详情、目录、翻页、滚动模式、字号及批注查看。修改/删除/导入会提示只读，不影响数据库。
6. 完成体验后，切回本地 `main` 并用原方式重启 8787；原共读室未被替换。

## 基础验证

- `python -m unittest server.test_nest_preview -v`
- `node --check private_vendor/nest/bridge.js`
- `node --test private_vendor/nest/test_bridge.mjs`

只覆盖受保护预览的源码组合、只读防护和正文/高亮字符偏移；交互丝滑程度以及 Safari/Android 输入法问题由 Sienna 实机验收。PR 未获得明确同意前绝不合并。

## 未来公开分享时

**不要公开含有 `private_vendor/nest/` 的整个仓库、commit 历史、安装包或构建产物**。将我们自己写的模型接入、FastAPI、记忆和共读技术方案整理成独立、干净的示例仓库；不得将 NEST 源码、样式或素材纳入公共演示。公开提及 NEST 时按照原许可证标注作者和链接。

来源：NEST UI，© nonchaiovo，https://github.com/nonchaiovo/nest-bookshelf-ui ，依其个人非商业许可证使用。
