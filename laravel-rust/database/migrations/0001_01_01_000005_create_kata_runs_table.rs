use laravel::db::Transaction;

pub async fn migrate(tx: &mut Transaction<'_>) -> laravel::Result<()> {
    tx.schema()
        .create("kata_runs", |table| {
            table.string("id").primary();
            table.string("created_at");
            table.string("updated_at");
            table.text("payload");
        })
        .await
}
