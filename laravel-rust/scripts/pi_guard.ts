import { lstatSync, realpathSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';

export default function guard(pi: any) {
    const root = realpathSync(process.cwd());
    const permitted = (path: string) => {
        const local = relative(root, path);
        return !isAbsolute(local) && !local.split(sep).some((part) =>
            ['..', '.git', '.jj', '.env', '.ssh'].includes(part.toLowerCase()));
    };
    pi.on('tool_call', (event: any) => {
        const deny = { block: true, reason: 'Only regular project files are available.' };
        if (!['read', 'edit', 'write'].includes(event.toolName) ||
            typeof event.input?.path !== 'string') return deny;
        const target = resolve(root, event.input.path);
        if (!permitted(target)) return deny;
        for (let path = target; path !== root; path = dirname(path)) {
            try {
                if (lstatSync(path).isSymbolicLink() || !permitted(realpathSync(path))) return deny;
            } catch (error: any) {
                if (error.code !== 'ENOENT') return deny;
            }
        }
        event.input.path = target;
    });
}
