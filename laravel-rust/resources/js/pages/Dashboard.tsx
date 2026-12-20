import '@fontsource-variable/manrope';
import '@fontsource-variable/jetbrains-mono';
import '@xyflow/react/dist/style.css';
import '../dashboard/style.css';

import { Head } from '@inertiajs/react';
import { App } from '../dashboard/App';

export default function Dashboard() {
    return (
        <>
            <Head title="Kata Dashboard" />
            <App />
        </>
    );
}
