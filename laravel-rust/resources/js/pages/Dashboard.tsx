import '@fontsource-variable/manrope';
import '@fontsource-variable/jetbrains-mono';
import '@xyflow/react/dist/style.css';
import '../dashboard/style.css';

import { Head } from '@inertiajs/react';
import { App } from '../dashboard/App';

export default function Dashboard({ kataVersion, kataRevision }: { kataVersion: string; kataRevision: string | null }) {
    return (
        <>
            <Head title="Kata Dashboard" />
            <App />
            <footer className="kata-version">
                Kata v{kataVersion}
                {kataRevision && <> · <abbr title={kataRevision}>{kataRevision.slice(0, 8)}</abbr></>}
            </footer>
        </>
    );
}
