mod handle_inertia_requests;

use laravel::http::{Next, middleware};
use laravel::prelude::*;
use serde_json::json;

pub use handle_inertia_requests::HandleInertiaRequests;

fn host_name(value: &str) -> &str {
    let value = value.trim();
    if let Some(rest) = value.strip_prefix('[') {
        return rest.split(']').next().unwrap_or(value);
    }
    match value.rsplit_once(':') {
        Some((host, port)) if !host.contains(':') && port.chars().all(|c| c.is_ascii_digit()) => host,
        _ => value,
    }
}

#[middleware]
pub async fn trusted_hosts(request: Request, next: Next) -> Response {
    let configured = std::env::var("SDLC_ALLOWED_HOSTS").unwrap_or_else(|_| "127.0.0.1,localhost,[::1]".to_string());
    let allowed: Vec<String> = configured
        .split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(|value| host_name(value).to_ascii_lowercase())
        .collect();
    let host = request.header("host").unwrap_or_default();
    if host.is_empty() || !allowed.iter().any(|item| item == &host_name(host).to_ascii_lowercase()) {
        return (StatusCode::BAD_REQUEST, Json(json!({"detail":"Untrusted host"}))).into_response();
    }
    next.run(request).await
}

#[middleware]
pub async fn example_middleware(request: Request, next: Next) -> Response {
    next.run(request).await
}
