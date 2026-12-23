import { useEffect, useState } from 'react';
import { Coins } from 'lucide-react';
import { api, type Run, type Usage } from './api';
import { addUsage } from './graph-state';

const columns = [
    ['total_tokens', 'Total'],
    ['input_tokens', 'Input'],
    ['output_tokens', 'Output'],
    ['cache_read_input_tokens', 'Cache read'],
    ['cache_creation_input_tokens', 'Cache write'],
    ['calls', 'Calls'],
] as const;

export function TokenUsage({ run, refresh }: { run?: Run; refresh: number }) {
    const [global, setGlobal] = useState<Usage>();
    const current = run?.steps?.reduce<Usage | undefined>((sum, step) => addUsage(sum, step.usage), undefined);
    useEffect(() => {
        const controller = new AbortController();
        const { signal } = controller;
        async function update() {
            try {
                const totals = await api.tokenUsage(signal);
                if (!signal.aborted) setGlobal(totals);
            } catch {
                if (!signal.aborted) setGlobal(undefined);
            }
        }
        void update();
        const timer = window.setInterval(update, 60_000);
        return () => {
            controller.abort();
            window.clearInterval(timer);
        };
    }, [run?.id, current?.total_tokens, refresh]);

    const rows: [string, Usage | undefined][] = [['All runs', global]];
    if (run) rows.push(['This run', current]);

    return (
        <article className="metric token-usage" aria-label="Token usage">
            <table>
                <thead>
                    <tr>
                        <th scope="col">
                            <span className="metric-label">
                                <Coins size={15} />
                                Tokens
                            </span>
                        </th>
                        {columns.map(([key, label]) => (
                            <th key={key} scope="col">
                                {label}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map(([label, usage]) => (
                        <tr key={label} className={label === 'This run' ? 'current-usage' : undefined}>
                            <th scope="row">{label}</th>
                            {columns.map(([key, heading]) => (
                                <td key={key} data-label={heading}>
                                    {usage?.[key]?.toLocaleString() ?? '—'}
                                </td>
                            ))}
                        </tr>
                    ))}
                </tbody>
            </table>
            <small>Finished steps only · All runs covers retained history · — Not reported</small>
        </article>
    );
}
