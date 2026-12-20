use laravel::Application;
use laravel::foundation::ApplicationBuilder;
use std::time::{SystemTime, UNIX_EPOCH};

/// Create a fresh application for tests, reading `.env.testing` or `.env` with the overrides below.
pub fn create() -> Application {
    configure().create()
}

pub fn configure() -> ApplicationBuilder {
    let nonce = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .expect("system clock before epoch")
        .as_nanos();
    let postgres = std::env::var("KATA_TEST_POSTGRES_URL").ok();
    if let Some(value) = &postgres {
        let name = value.rsplit('/').next().unwrap_or_default();
        assert!(
            (value.starts_with("postgres://") || value.starts_with("postgresql://"))
                && name.starts_with("kata_test_")
                && name.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_'),
            "Expected an explicit disposable PostgreSQL database named kata_test_*"
        );
    }
    let database_url = if let Some(url) = postgres.clone() {
        url
    } else {
        let database =
            std::env::temp_dir().join(format!("kata-laravel-rust-test-{}-{nonce}.sqlite", std::process::id()));
        let _ = std::fs::remove_file(&database);
        format!("sqlite:{}", database.display())
    };
    crate::configure()
        .for_testing(env!("CARGO_MANIFEST_DIR"))
        .with_env("DATABASE_URL", database_url)
        .with_envs([
            ("APP_ENV", "testing"),
            ("DB_CONNECTION", if postgres.is_some() { "postgres" } else { "sqlite" }),
            ("APP_DEBUG", "true"),
            ("BCRYPT_ROUNDS", "4"),
            ("BROADCAST_CONNECTION", "discard"),
            ("CACHE_STORE", "memory"),
            ("FEATURE_STORE", "memory"),
            ("INERTIA_SSR", "false"),
            ("MAIL_MAILER", "log"),
            ("OTEL_SDK_DISABLED", "true"),
            ("QUEUE_CONNECTION", "database"),
            ("SEARCH_ENGINE", "database"),
            ("SESSION_DRIVER", "memory"),
            ("SMS_SENDER", "log"),
            ("WORKFLOW_STORE", "database"),
        ])
        .refresh_database()
}
