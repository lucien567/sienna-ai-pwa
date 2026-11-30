# Pi 启动命令简化

## 概述

简化 Pi 独立终端的启动方式，支持从 Termux 任意目录直接使用 `pi` 命令，自动进入小家最新开发项目（`sienna-ai-pwa`），并复用现有模型配置。

## 改进内容

### 启动脚本
创建 `~/.local/bin/pi` 包装脚本，实现以下功能：
- 从任意目录启动 Pi
- 自动切换到 `~/sienna-ai-pwa` 项目目录
- 传递所有命令行参数
- 复用现有的模型配置和环保变量

### Shell 配置
更新 `~/.bashrc`：
- 添加 `~/.local/bin` 到 PATH
- 创建 `pi` 别名便于快速调用

## 使用方式

```bash
# 从任意目录启动
pi --version

# 进入 Pi 对话
pi

# 执行特定命令
pi pwd
pi ls -la src/
```

## 技术细节

- 启动脚本使用完整路径：`/data/data/com.termux/files/usr/bin/bash`
- 调用 Pi CLI：`~/.local/share/sienna-pi/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js`
- 自动进入项目：`cd ~/sienna-ai-pwa`
- 验证项目存在性，不存在时报错并退出

## 验证

```bash
# 测试从其他目录启动
cd /tmp && pi --version
# 输出：1.7.0

# 验证正确进入项目目录
cd /tmp && pi pwd
# 输出提示：已进入 sienna-ai-pwa 目录
```

## 优势

1. **简化操作**：一个字符的命令替代冗长路径
2. **自动定位**：无需手动切换项目目录
3. **配置复用**：保留现有模型设置和环境变量
4. **全局可用**：从 Termux 任意位置快速启动
