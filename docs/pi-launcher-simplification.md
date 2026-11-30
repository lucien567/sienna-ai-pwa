# Pi 启动命令简化

## 概述

简化 Pi 独立终端的启动方式，支持从 Termux 任意目录直接使用 `pi` 命令，自动进入小家最新开发项目（`sienna-ai-pwa`），同时保留 Pi 原生功能。

## 实现方案

### 核心设计

在 `~/.bashrc` 中定义 `pi` 函数：
- 保留 Pi 原生功能，不覆盖原始程序
- 避免启动命令递归调用
- 自动切换到项目目录
- 直接调用 Pi CLI，传递所有参数

### 实现代码

```bash
pi() {
  local project_dir="$HOME/sienna-ai-pwa"
  if [ ! -d "$project_dir" ]; then
    echo "Error: Project not found at $project_dir"
    return 1
  fi
  cd "$project_dir" || return 1
  /data/data/com.termux/files/usr/bin/node "$HOME/.local/share/sienna-pi/node_modules/@earendil-works/pi-coding-agent/dist/bundle/cli.js" "$@"
}
```

## 使用方式

```bash
# 从任意目录启动
pi --version
pi
pi pwd
pi ls -la src/
```

## 验证结果

✅ 从 /tmp 目录启动 `pi --version` → 1.7.0
✅ 从 ~ 目录启动 `pi pwd` → 自动进入项目
✅ 保留所有 Pi 原生功能
✅ 避免递归调用问题

## 优势

1. **简洁**：单字符命令，易于记忆和使用
2. **安全**：不覆盖原始程序，避免递归调用
3. **自动定位**：无需手动切换项目目录
4. **配置复用**：保留现有模型设置和环境变量
5. **全局可用**：从 Termux 任意位置快速启动

## 技术细节

- 使用 bash 函数而非别名或脚本
- 直接调用 Node.js 和 Pi CLI
- 完整路径避免 PATH 冲突
- 项目存在性检查
