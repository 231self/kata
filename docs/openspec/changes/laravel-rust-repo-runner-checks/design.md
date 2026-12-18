## Design

Keep Git/jj, runner CLIs, and Docker as external adapters behind Rust traits. Candidate commits and artifacts remain in the work root and are sealed in a private repository. Each runner invocation gets a filtered environment, explicit timeout, concurrency limit, and event stream. Docker checks use the same hardened offline container options and capture bounded output.
