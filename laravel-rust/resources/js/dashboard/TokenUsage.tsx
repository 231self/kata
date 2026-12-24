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

    const rows: { label: string; usage?: Usage; model?: boolean }[] = [{ label: 'All runs', usage: global }];
    if (run) {
        rows.push({ label: 'This run', usage: current });
        const models = Object.entries(run.usage_by_model ?? {}).sort(
            ([, left], [, right]) => (right.total_tokens ?? 0) - (left.total_tokens ?? 0),
        );
        for (const [model, usage] of models) {
            rows.push({ label: `Model · ${model}`, usage, model: true });
        }
    }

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
                    {rows.map(({ label, usage, model }) => (
                        <tr key={label} className={model ? 'token-model-row' : undefined}>
                            <th scope="row">{label}</th>
                            {columns.map(([key]) => (
                                <td key={key}>{usage?.[key]?.toLocaleString() ?? '—'}</td>
                            ))}
                        </tr>
                    ))}
                </tbody>
            </table>
            <small>Reported usage from finished steps · Per-model usage shown for this run · All runs includes retained history · — Not reported</small>
        </article>
    );
}
