import { lstatSync, realpathSync } from "node:fs";
import { dirname, isAbsolute, relative, resolve, sep } from "node:path";

export default function worktreeGuard(pi) {
  const root = realpathSync(process.cwd());
  function inside(path: string) {
    const local = relative(root, path);
    return !isAbsolute(local) && local !== ".." && !local.startsWith(".." + sep) &&
      !local.split(sep).some((part) => [".git", ".jj"].includes(part.toLowerCase()));
  }
  pi.on("tool_call", (event) => {
    const deny = { block: true, reason: "Only worktree files are available." };
    const path = event.input.path;
    if (!["read", "write", "edit"].includes(event.toolName) || typeof path !== "string") return deny;
    const target = resolve(root, path);
    if (!inside(target)) return deny;
    // Deny symlink traversal, including a dangling link used as a write destination.
    let current = target;
    while (current !== root) {
      try {
        if (lstatSync(current).isSymbolicLink() || !inside(realpathSync(current))) return deny;
      } catch (error) {
        if (error.code !== "ENOENT") return deny;
      }
      current = dirname(current);
    }
    event.input.path = target;
  });
}
