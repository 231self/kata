use laravel::db::Transaction;

pub async fn migrate(tx: &mut Transaction<'_>) -> laravel::Result<()> {
    tx.schema()
        .create("kata_feature_flows", |table| {
            table.string("id").primary();
            table.string("updated_at");
            table.text("graph");
        })
        .await
}
