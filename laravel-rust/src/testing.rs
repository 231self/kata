use laravel::Application;
use laravel::foundation::ApplicationBuilder;
use std::time::{SystemTime, UNIX_EPOCH};

/// Create a fresh application for tests, reading `.env.testing` or `.env` with the overrides below.
pub fn create() -> Application {
    configure().create()
}

pub fn configure() -> ApplicationBuilder {
    let nonce = SystemTime::now().duration_since(UNIX_EPOCH).expect("system clock before epoch").as_nanos();
    let database = std::env::temp_dir().join(format!("kata-laravel-rust-test-{}-{nonce}.sqlite", std::process::id()));
    let _ = std::fs::remove_file(&database);
    let database_url = format!("sqlite:{}", database.display());
    crate::configure()
        .for_testing(env!("CARGO_MANIFEST_DIR"))
        .with_env("DATABASE_URL", database_url)
        .with_envs([
            ("APP_ENV", "testing"),
            ("DB_CONNECTION", "sqlite"),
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
