use std::process::ExitCode;

// mimalloc handles a server's many small, short-lived allocations across threads faster than the system allocator...
#[global_allocator]
static GLOBAL: mimalloc::MiMalloc = mimalloc::MiMalloc;

fn help() {
    println!(
        concat!(
            "kata {} — agentic SDLC loop\n\n",
            "Usage:\n",
            "  kata --version | -V                 Print the Kata version\n",
            "  kata --help | -h                    Print this help\n",
            "  kata migrate --force                Run pending database migrations\n",
            "  kata                                Start the HTTP server\n",
            "  kata queue:work --sleep=1           Start a database queue worker\n",
            "  kata schedule:run                   Run due scheduled tasks\n",
            "  sh scripts/serve-kata.sh            Start server and worker together\n",
            "  kata list                           List all framework commands\n",
            "  kata help <command>                 Show help for one command\n\n",
            "Build from source: npm run build, then cargo build --release --locked.\n",
            "The dashboard and views are embedded in the kata binary.\n\n",
            "Environment used when running: APP_KEY, DB_CONNECTION, DATABASE_URL,\n",
            "SERVER_HOST, SERVER_PORT, KATA_DISCOVERY_CONFIG, SDLC_FEATURE_PROJECTS,\n",
            "SDLC_FEATURE_WORKSPACE_ROOTS, KATA_SCRATCH_ROOT.\n\n",
            "See README.md and laravel-rust/CUTOVER.md for full configuration."
        ),
        env!("CARGO_PKG_VERSION")
    );
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().collect();
    if args.len() == 2 && matches!(args[1].as_str(), "--version" | "-V") {
        println!("kata {}", env!("CARGO_PKG_VERSION"));
        return ExitCode::SUCCESS;
    }
    if args.len() == 2 && matches!(args[1].as_str(), "--help" | "-h") {
        help();
        return ExitCode::SUCCESS;
    }
    app::configure().run()
}
