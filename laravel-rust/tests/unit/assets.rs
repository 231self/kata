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
