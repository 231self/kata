use serde_json::json;
#[test]
fn project_registry_requires_nullable_or_string_github_repo() {
    let valid = json!({"name":"n","checkout":"/tmp","base_branch":"main","github_repo":null});
    let missing = json!({"name":"n","checkout":"/tmp","base_branch":"main"});
    let invalid = json!({"name":"n","checkout":"/tmp","base_branch":"main","github_repo":false});
    assert!(super::valid_project_entry(&valid));
    assert!(!super::valid_project_entry(&missing));
    assert!(!super::valid_project_entry(&invalid));
    assert!(
        valid.as_object().unwrap().contains_key("github_repo")
            && (valid["github_repo"].is_null() || valid["github_repo"].as_str().is_some())
    );
    assert!(!missing.as_object().unwrap().contains_key("github_repo"));
    assert!(!(invalid["github_repo"].is_null() || invalid["github_repo"].as_str().is_some()));
}
