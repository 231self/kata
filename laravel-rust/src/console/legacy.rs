use laravel::console::{Console, command};
use laravel::db;
use serde_json::{Value, json};
use std::{collections::BTreeMap, fs, io::Error, path::Path};

fn validate_lineage(bytes: &[u8], issues: &[Value]) -> std::io::Result<()> {
    let mut runs = BTreeMap::new();
    for line in bytes.split(|b| *b == b'\n').filter(|s| !s.is_empty()) {
        let (table, row): (String, Value) = serde_json::from_slice(line)?;
        if table == "runs" {
            let id = row["id"].as_str().ok_or_else(|| Error::other("Invalid run id"))?;
            if let Some(files) = row["outcome"]["files"].as_array() {
                let diffs = row["_diffs"]
                    .as_array()
                    .ok_or_else(|| Error::other("Missing legacy diffs"))?;
                if files.len() != diffs.len()
                    || files.len() > 500
                    || files.iter().any(|file| !file["path"].is_string())
                    || diffs
                        .iter()
                        .any(|diff| !diff["text"].is_string() || !diff["truncated"].is_boolean())
                {
                    return Err(Error::other("Inconsistent legacy file references"));
                }
            }
            runs.insert(id.to_owned(), (row["lineage"].clone(), row["chain"].clone()));
        }
    }
    let mut gaps = vec![];
    for (id, (lineage, chain)) in &runs {
        let mut expected = if lineage.is_null() {
            vec![]
        } else {
            let parent = lineage["source_run"]
                .as_str()
                .ok_or_else(|| Error::other("Invalid parent"))?;
            match runs.get(parent) {
                Some((_, ancestors)) if lineage.get("source_unavailable").is_none() => ancestors
                    .as_array()
                    .ok_or_else(|| Error::other("Invalid ancestry"))?
                    .clone(),
                None if lineage["source_unavailable"] == true => {
                    gaps.push(json!({"run":id,"missing_parent":parent}));
                    vec![json!(parent)]
                }
                _ => return Err(Error::other("Unverified parent reference")),
            }
        };
        expected.push(json!(id));
        if chain.as_array() != Some(&expected) {
            return Err(Error::other("Inconsistent run chain"));
        }
    }
    if gaps != issues {
        return Err(Error::other("Unresolved or unreported legacy references"));
    }
    Ok(())
}

/// Import offline history into an empty, migrated Kata database.
#[command("kata:import-history")]
async fn import_history(
    directory: String,
    #[arg(long)] rehearsal: bool,
    #[arg(long)] acknowledge_gaps: Option<String>,
    console: &mut Console,
) -> laravel::Result<()> {
    let root = Path::new(&directory);
    let report: Value = serde_json::from_slice(&fs::read(root.join("report.json"))?)?;
    let bytes = fs::read(root.join("projections.ndjson"))?;
    if crate::workflows::delivery::digest(&bytes) != report["sha256"] {
        return Err(Error::other("Projection checksum mismatch").into());
    }
    let issues = report["issues"]
        .as_array()
        .ok_or_else(|| Error::other("Missing issue report"))?;
    if rehearsal && std::env::var("APP_ENV").as_deref() != Ok("testing") {
        return Err(Error::other("Rehearsal requires testing environment").into());
    }
    if !rehearsal {
        validate_lineage(&bytes, issues)?;
        if !issues.is_empty() && acknowledge_gaps.as_deref() != report["sha256"].as_str() {
            return Err(Error::other("Broken legacy references; production import blocked").into());
        }
    }
    let mut totals =
        json!({"runs":0,"events":0,"steps":0,"approvals":0,"artifacts":0,"feedback":0,"flows":0,"workspaces":0});
    db::transaction(async |tx|{
        let rows=db::query!(tx,"SELECT id FROM kata_runs UNION ALL SELECT id FROM kata_feature_flows UNION ALL SELECT id FROM kata_workspaces LIMIT 1").select().await?;
        if !rows.is_empty(){return Err(Error::other("Destination must be empty").into())}
        for line in bytes.split(|b|*b==b'\n').filter(|s|!s.is_empty()) {
            let (table,row):(String,Value)=serde_json::from_slice(line)?;
            let field=|name:&str|row[name].as_str().ok_or_else(||Error::other("Invalid history record"));
            let id=field("id")?;
            let now=crate::routes::runs::iso_now();
            match table.as_str(){
                "runs"=>{
                    let created=field("created_at")?;
                    let updated=field("updated_at")?;
                    if row["_legacy"]!=true || !matches!(field("status")?,"failed"|"succeeded"|"rejected"|"stopped") {
                        return Err(Error::other("Cannot import active runs").into())
                    }
                    for key in ["events","artifacts","steps","approvals","feedback"] {
                        let items=row[key].as_array().ok_or_else(||Error::other("Missing related rows"))?;
                        if items.iter().any(|item|item["run_id"]!=id) {
                            return Err(Error::other("Cross-run reference").into())
                        }
                        totals[key]=json!(totals[key].as_u64().unwrap()+items.len() as u64);
                    }
                    let payload=row.to_string();
                    db::query!(tx,"INSERT INTO kata_runs (id,created_at,updated_at,payload) VALUES ({id},{created},{updated},{payload})").insert().await?;
                }
                "flows"=>{
                    let graph=row["graph"].to_string();
                    db::query!(tx,"INSERT INTO kata_feature_flows (id,updated_at,graph) VALUES ({id},{now},{graph})").insert().await?;
                }
                "workspaces"=>{
                    let name=field("name")?;
                    let checkout=field("checkout")?;
                    db::query!(tx,"INSERT INTO kata_workspaces (id,name,checkout,created_at) VALUES ({id},{name},{checkout},{now})").insert().await?;
                }
                _=>return Err(Error::other("Unexpected projection").into())
            }
            totals[&table]=json!(totals[&table].as_u64().unwrap()+1);
        }
        if totals!=report["counts"] {return Err(Error::other("History count mismatch").into())}
        Ok(())
    }).await?;
    console.line(format!("Imported {totals}; unresolved references: {}", issues.len()));
    Ok(())
}
