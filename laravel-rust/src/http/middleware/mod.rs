mod handle_inertia_requests;

use laravel::http::{Next, middleware};
use laravel::prelude::*;
use serde_json::json;
use subtle::ConstantTimeEq;

pub use handle_inertia_requests::HandleInertiaRequests;

fn host_name(value: &str) -> Option<&str> {
    let (name, suffix) = if value.starts_with('[') {
        let end = value.find(']')?;
        value[1..end].parse::<std::net::Ipv6Addr>().ok()?;
        value.split_at(end + 1)
    } else {
        value.split_at(value.find(':').unwrap_or(value.len()))
    };
    if !suffix.is_empty() {
        let port = suffix.strip_prefix(':')?;
        if !port.bytes().all(|c| c.is_ascii_digit()) {
            return None;
        }
        port.parse::<u16>().ok()?;
    }
    (!name.is_empty()).then_some(name)
}

#[middleware]
pub async fn trusted_hosts(request: Request, next: Next) -> Response {
    let configured = std::env::var("SDLC_ALLOWED_HOSTS").unwrap_or_else(|_| "127.0.0.1,localhost,[::1]".to_string());
    let allowed: Vec<String> = configured
        .split(',')
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .filter_map(host_name)
        .map(str::to_ascii_lowercase)
        .collect();
    let host = request.header("host").unwrap_or_default();
    if request.headers().get_all("host").iter().count() != 1
        || !host_name(host).is_some_and(|name| allowed.iter().any(|item| item.eq_ignore_ascii_case(name)))
    {
        return (StatusCode::BAD_REQUEST, Json(json!({"detail":"Untrusted host"}))).into_response();
    }
    if !matches!(request.method().as_str(), "GET" | "HEAD" | "OPTIONS")
        && (request.header("sec-fetch-site") == Some("cross-site")
            || request.header("origin").is_some_and(|v| {
                !v.strip_prefix("https://")
                    .or_else(|| v.strip_prefix("http://"))
                    .is_some_and(|origin| origin.eq_ignore_ascii_case(host))
            }))
    {
        return (StatusCode::FORBIDDEN, Json(json!({"detail":"Untrusted origin"}))).into_response();
    }
    let probe = request.method().as_str() == "GET" && matches!(request.path(), "/api/version" | "/api/health" | "/up");
    if !probe && !matches!(laravel::config().app.env, laravel::config::app::Environment::Testing) {
        let expected = std::env::var("KATA_OPERATOR_AUTH_SHA256")
            .ok()
            .filter(|value| !value.is_empty());
        if let Some(expected) = expected {
            let valid = request.headers().get_all("authorization").iter().count() == 1
                && request
                    .header("authorization")
                    .and_then(|v| v.strip_prefix("Basic "))
                    .is_some_and(|credentials| {
                        let actual = crate::workflows::delivery::digest(credentials);
                        !credentials.is_empty() && bool::from(actual.as_bytes().ct_eq(expected.as_bytes()))
                    });
            if !valid {
                return (
                    StatusCode::UNAUTHORIZED,
                    [("www-authenticate", "Basic realm=\"Kata operator\"")],
                    Json(json!({"detail":"Operator credentials required"})),
                )
                    .into_response();
            }
        } else if !std::env::var("KATA_LOCAL_NO_AUTH").is_ok_and(|value| value == "true") {
            return (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(json!({"detail":"Operator access is not configured"})),
            )
                .into_response();
        }
    }
    next.run(request).await
}
