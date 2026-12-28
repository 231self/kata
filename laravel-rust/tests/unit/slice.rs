use super::*;

fn input() -> (Value, Value) {
    (
        json!({"allowed_paths":["src","tests"]}),
        json!({"acceptance":["first","second"]}),
    )
}

fn plan(slices: Value) -> Value {
    json!({"split": slices.as_array().is_some_and(|items| items.len() > 1), "reason": "test", "slices": slices})
}

fn slice(id: &str, path: &str, requirement: &str, depends_on: Value) -> Value {
    json!({
        "id": id,
        "title": id,
        "goal": "Do the slice",
        "requirements": [requirement],
        "allowed_paths": [path],
        "acceptance": ["Works"],
        "depends_on": depends_on,
    })
}

#[test]
fn slice_plan_validates_ownership_requirements_and_cycles() {
    let (project, spec) = input();
    let valid = plan(json!([
        slice("api", "src/api", "R1", json!([])),
        slice("ui", "src/ui", "R2", json!(["api"])),
    ]));
    assert!(validate(&valid, &project, &spec).is_ok());
    assert_eq!(order(valid["slices"].as_array().unwrap()).unwrap(), ["api", "ui"]);

    let overlap = plan(json!([
        slice("api", "src", "R1", json!([])),
        slice("ui", "src/ui", "R2", json!([])),
    ]));
    assert_eq!(validate(&overlap, &project, &spec), Err("Slice paths overlap"));
    let outside = plan(json!([
        slice("api", "cargo", "R1", json!([])),
        slice("ui", "src/ui", "R2", json!([])),
    ]));
    assert_eq!(validate(&outside, &project, &spec), Err("Slice path outside project"));
    let missing = plan(json!([
        slice("api", "src/api", "R1", json!([])),
        slice("ui", "src/ui", "R1", json!([])),
    ]));
    assert_eq!(validate(&missing, &project, &spec), Err("Uncovered requirement"));
    let cycle = plan(json!([
        slice("api", "src/api", "R1", json!(["ui"])),
        slice("ui", "src/ui", "R2", json!(["api"])),
    ]));
    assert_eq!(validate(&cycle, &project, &spec), Err("Slice dependency cycle"));
    let unknown = plan(json!([
        slice("api", "src/api", "R1", json!(["missing"])),
        slice("ui", "src/ui", "R2", json!([])),
    ]));
    assert_eq!(validate(&unknown, &project, &spec), Err("Invalid slice dependency"));
    let self_dependency = plan(json!([
        slice("api", "src/api", "R1", json!(["api"])),
        slice("ui", "src/ui", "R2", json!([])),
    ]));
    assert_eq!(
        validate(&self_dependency, &project, &spec),
        Err("Invalid slice dependency")
    );
}

#[test]
fn slice_order_is_topological_and_preserves_original_order_when_ready() {
    let slices = vec![
        slice("c", "src/c", "R1", json!(["a"])),
        slice("a", "src/a", "R1", json!([])),
        slice("b", "src/b", "R2", json!([])),
    ];
    assert_eq!(order(&slices).unwrap(), ["a", "b", "c"]);
}
