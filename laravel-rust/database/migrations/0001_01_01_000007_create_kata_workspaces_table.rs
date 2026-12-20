use laravel::db::Transaction;

pub async fn migrate(tx: &mut Transaction<'_>) -> laravel::Result<()> {
    tx.schema()
        .create("kata_workspaces", |table| {
            table.string("id").primary();
            table.string("name");
            table.string("checkout");
            table.string("created_at");
        })
        .await
}
