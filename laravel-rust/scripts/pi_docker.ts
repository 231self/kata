import { execFile } from 'node:child_process';
import { Type } from 'typebox';

export default function dockerCommands(pi: any) {
    const container = process.env.KATA_COMMAND_CONTAINER;
    if (!container || !/^kata-pi-[a-f0-9]{32}$/.test(container)) throw Error('Missing Kata container');
    pi.on('tool_call', (event: any) => {
        if (event.toolName !== 'docker_exec') return { block: true, reason: 'Docker commands only.' };
    });
    pi.registerTool({
        name: 'docker_exec',
        label: 'Docker command',
        description: 'Inspect, edit and test the disposable checkout in /workspace.',
        parameters: Type.Object({ command: Type.String({ minLength: 1, maxLength: 100000 }) }),
        async execute(_id: string, { command }: {command:string}, signal: AbortSignal) {
            const text = await new Promise<string>((resolve) => {
                execFile('docker', ['exec', container, '/bin/sh', '-c', command],
                    { signal, maxBuffer: 1024 * 1024, timeout: 300000, encoding: 'utf8', env: {PATH:process.env.PATH} },
                    (error, stdout, stderr) => resolve(
                        `Exit: ${error ? error.code ?? 'interrupted' : 0}\n${(stdout + stderr).slice(-24000)}`));
            });
            return { content: [{ type: 'text', text }], details: {} };
        },
    });
}
