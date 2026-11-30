import { lstatSync } from "node:fs";
import { isAbsolute, relative, resolve, sep } from "node:path";

function checkedPath(root, input) {
  const original = String(input || ".");
  const parts = relative(root, resolve(root, original)).split(sep);
  if (parts[0] === ".." || isAbsolute(parts.join(sep))) return false;
  let current = root;
  for (const part of parts.filter(Boolean)) {
    if (/^(?:\.(?!gitignore$)|backend$|node_modules$)|\.(?:db|sqlite3?|pem|key)(?:$|[-.])/i.test(part)) return false;
    current = resolve(current, part);
    try {
      if (lstatSync(current).isSymbolicLink()) return false;
    } catch (error) {
      if (error.code !== "ENOENT") return false;
    }
  }
  return true;
}

export default function guard(pi) {
  pi.on("tool_call", async (event, ctx) => {
    if (event.toolName === "bash") {
      const command = String(event.input.command || "");
      if (!command || command.length > 2000) return { block: true, reason: "命令超出审批长度。" };
      if (!(await ctx.ui.confirm("批准项目命令", command, {timeout: 90000}))) {
        return { block: true, reason: "用户未批准命令。" };
      }
      return;
    }
    if (!["read", "write", "edit"].includes(event.toolName) || !checkedPath(ctx.cwd, event.input.path)) {
      return { block: true, reason: "仅允许访问当前项目内的普通文件。" };
    }
  });
}
