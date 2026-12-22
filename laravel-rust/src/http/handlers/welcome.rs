use laravel::inertia::{self, Page, props};

pub async fn show() -> Page {
    inertia::render(
        "Dashboard",
        props! {
            laravelVersion => laravel::VERSION,
            kataVersion => env!("CARGO_PKG_VERSION"),
            kataRevision => release_revision(),
        },
    )
}

fn release_revision() -> Option<String> {
    let manifest = std::env::current_exe().ok()?.with_file_name("release.json");
    let bytes = std::fs::read(manifest).ok()?;
    let release: serde_json::Value = serde_json::from_slice(&bytes).ok()?;
    let revision = release["revision"].as_str()?;
    (revision.len() == 40 && revision.bytes().all(|byte| byte.is_ascii_hexdigit())).then(|| revision.to_owned())
}
