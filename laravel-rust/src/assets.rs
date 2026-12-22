use laravel::axum::http::header::{CACHE_CONTROL, CONTENT_TYPE};
use laravel::prelude::*;
use laravel::routing::Params;
use laravel::view::Html;
use serde_json::Value;
use std::sync::OnceLock;

fn public() -> laravel::embed::Embedded {
    laravel::embed!("public")
}

fn manifest() -> &'static Value {
    static MANIFEST: OnceLock<Value> = OnceLock::new();
    MANIFEST.get_or_init(|| {
        let bytes = public()
            .get("build/manifest.json")
            .expect("the embedded dashboard manifest is missing");
        serde_json::from_slice(bytes).expect("the embedded dashboard manifest is invalid")
    })
}

pub fn asset_tags() -> &'static str {
    static TAGS: OnceLock<String> = OnceLock::new();
    TAGS.get_or_init(|| {
        let entry = &manifest()["resources/js/app.tsx"];
        let mut tags = String::new();
        if let Some(stylesheets) = entry["css"].as_array() {
            for file in stylesheets.iter().filter_map(Value::as_str) {
                tags.push_str(&format!(
                    "<link rel=\"stylesheet\" href=\"/build/{}\">\n        ",
                    escape(file)
                ));
            }
        }
        let script = entry["file"].as_str().expect("the embedded dashboard entry is missing");
        tags.push_str(&format!(
            "<script type=\"module\" src=\"/build/{}\"></script>",
            escape(script)
        ));
        tags
    })
}

pub fn manifest_version() -> &'static str {
    static VERSION: OnceLock<String> = OnceLock::new();
    VERSION.get_or_init(|| {
        crate::workflows::delivery::digest(
            public()
                .get("build/manifest.json")
                .expect("the embedded dashboard manifest is missing"),
        )
    })
}

pub fn root_view(page: &laravel::inertia::RootPage<'_>) -> laravel::Result<Html> {
    page.view("kata::app")
        .with_html("assets", Html::raw(asset_tags()))
        .render()
}

fn escape(value: &str) -> String {
    value
        .replace('&', "&amp;")
        .replace('"', "&quot;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
}

fn content_type(path: &str) -> &'static str {
    match path.rsplit('.').next() {
        Some("js") => "text/javascript; charset=utf-8",
        Some("css") => "text/css; charset=utf-8",
        Some("woff2") => "font/woff2",
        Some("ico") => "image/x-icon",
        Some("txt") => "text/plain; charset=utf-8",
        Some("json") => "application/json",
        _ => "application/octet-stream",
    }
}

fn serve(path: &str, cache: &'static str) -> Response {
    let Some(bytes) = public().get(path) else {
        return (StatusCode::NOT_FOUND, "Not found").into_response();
    };
    (
        [(CONTENT_TYPE, content_type(path)), (CACHE_CONTROL, cache)],
        laravel::axum::body::Body::from(bytes),
    )
        .into_response()
}

pub async fn build_asset(Params(path): Params<String>) -> Response {
    serve(&format!("build/{path}"), "public, max-age=31536000, immutable")
}

pub async fn favicon() -> Response {
    serve("favicon.ico", "no-cache")
}

pub async fn robots() -> Response {
    serve("robots.txt", "no-cache")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_binary_embeds_the_dashboard_and_its_entry_asset() {
        let file = manifest()["resources/js/app.tsx"]["file"].as_str().unwrap();
        assert!(public().get(&format!("build/{file}")).is_some());
        assert!(public().get("build/manifest.json").is_some());
        assert!(asset_tags().contains("type=\"module\""));
        assert!(asset_tags().contains("/build/assets/"));
        assert_eq!(manifest_version().len(), 64);
    }
}
