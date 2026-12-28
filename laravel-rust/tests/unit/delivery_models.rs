use super::*;

#[test]
fn role_defaults_and_overrides_include_effort() {
    let config = json!({"models":{
        "plan":{"model":"astra","effort":"medium"},
        "implement":{"model":"sol","effort":"high"},
        "repair":"astra"
    }});
    assert_eq!(
        pi_model(&config, &json!({"model":null}), "implement").unwrap(),
        ("sol", Some("high"))
    );
    assert_eq!(
        pi_model(&config, &json!({"model":null}), "repair").unwrap(),
        ("astra", None)
    );
    assert_eq!(
        pi_model(&config, &json!({"model":null}), "supervisor").unwrap(),
        ("astra", Some("medium"))
    );
    assert_eq!(
        pi_model(&config, &json!({"model":null}), "reproduce").unwrap(),
        ("sol", Some("high"))
    );
    assert_eq!(
        pi_model(&config, &json!({"model":{"model":"other","effort":"low"}}), "implement").unwrap(),
        ("other", Some("low"))
    );
}
