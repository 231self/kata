use super::*;

#[test]
fn native_timeout_defaults_and_overrides_are_scoped_per_invocation() {
    let config = json!({"implementation_timeout_seconds": 1800});
    let implementation = json!({"node":"implement"});
    let default = native_runner_command(&json!({}), &implementation).unwrap();
    assert_eq!(default.get_program(), "timeout");
    assert!(default.get_args().eq(["-k", "5", "1200"]));
    let configured = native_runner_command(&config, &implementation).unwrap();
    assert!(configured.get_args().eq(["-k", "5", "1800"]));

    for node in [
        "plan",
        "repair",
        "reproduce",
        "acceptance",
        "maintainability",
        "supervisor",
        "suggest",
    ] {
        let command = native_runner_command(&config, &json!({"node":node})).unwrap();
        assert!(command.get_args().eq(["-k", "5", "600"]), "{node}");
    }
    for node in ["plan", "implement", "acceptance", "repair"] {
        let request = json!({"node":node,"runner_timeout_seconds":2700});
        let command = native_runner_command(&config, &request).unwrap();
        assert!(command.get_args().eq(["-k", "5", "2700"]), "{node}");
    }
}

#[test]
fn timeouts_are_bounded_integer_seconds() {
    assert_eq!(runner_timeout(&Value::Null), Ok(None));
    assert_eq!(runner_timeout(&json!(1)), Ok(Some(1)));
    assert_eq!(runner_timeout(&json!(3600)), Ok(Some(3600)));
    for invalid in [json!(0), json!(-1), json!(3601), json!(1.5), json!("60"), json!(false)] {
        assert!(runner_timeout(&invalid).is_err());
        let config = json!({"implementation_timeout_seconds":invalid});
        assert!(native_runner_command(&config, &json!({"node":"implement"})).is_err());
    }
}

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
