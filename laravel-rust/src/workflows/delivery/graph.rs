use serde_json::Value;

fn edges<'a>(graph: &'a Value, node: &'a str) -> impl Iterator<Item = &'a Value> {
    graph["edges"]
        .as_array()
        .into_iter()
        .flatten()
        .filter(move |edge| edge["source"] == node)
}

fn target<'a>(graph: &'a Value, node: &'a str, result: &str) -> Option<&'a str> {
    let mut fallback = None;
    let mut matched = None;
    for edge in edges(graph, node) {
        let next = edge["target"].as_str()?;
        let condition = &edge["condition"];
        if condition.is_null() {
            if fallback.replace(next).is_some() {
                return None;
            }
        } else if condition["op"] == "eq"
            && condition["path"]
                == if node == "review_route" {
                    "output.route"
                } else {
                    "output.status"
                }
        {
            if condition["value"] == result && matched.replace(next).is_some() {
                return None;
            }
        } else {
            return None;
        }
    }
    matched.or(fallback)
}

pub(crate) fn valid(graph: &Value) -> bool {
    let nodes = &graph["nodes"];
    if graph["entry"] != "intake"
        || !graph["max_steps"].as_u64().is_some_and(|n| (8..=1000).contains(&n))
        || nodes["outcome_review"]["kind"] != "approval"
        || nodes["review"]["kind"] != "fork"
        || nodes["review"]["join"] != "review_join"
        || nodes["review_join"]["kind"] != "join"
    {
        return false;
    }
    let Some(all) = nodes.as_object() else { return false };
    if all
        .values()
        .any(|n| !n["max_visits"].is_null() && !n["max_visits"].as_u64().is_some_and(|v| (1..=1000).contains(&v)))
    {
        return false;
    }
    let mut branches = edges(graph, "review")
        .map(|e| e["target"].as_str().unwrap_or_default())
        .collect::<Vec<_>>();
    branches.sort_unstable();
    if branches != ["acceptance", "maintainability"] || edges(graph, "review").any(|e| !e["condition"].is_null()) {
        return false;
    }
    if graph["id"] == "feature-bugfix" {
        if nodes["intake"]["kind"] != "action"
            || nodes["reproduce"]["kind"] != "action"
            || target(graph, "intake", "pass") != Some("reproduce")
            || target(graph, "reproduce", "reproduced") != Some("implement")
            || target(graph, "reproduce", "not_reproduced") != Some("not_reproduced")
        {
            return false;
        }
    } else if [("intake", "baseline"), ("baseline", "plan"), ("plan", "implement")]
        .iter()
        .any(|&(from, to)| nodes[from]["kind"] != "action" || target(graph, from, "pass") != Some(to))
    {
        return false;
    }
    for (from, to) in [
        ("implement", "checks"),
        ("checks", "review"),
        ("acceptance", "review_join"),
        ("maintainability", "review_join"),
        ("review_join", "review_route"),
        ("review_route", "package"),
        ("package", "draft"),
        ("draft", "outcome_review"),
    ] {
        if (from != "review_join" && nodes[from]["kind"] != "action") || target(graph, from, "pass") != Some(to) {
            return false;
        }
    }
    for node in ["checks", "review_route"] {
        match target(graph, node, "actionable_failure") {
            Some("repair")
                if nodes["repair"]["kind"] == "action" && target(graph, "repair", "pass") == Some("checks") =>
            {
                ()
            }
            Some(end) if nodes[end]["kind"] == "terminal" && nodes[end]["params"]["status"] == "failed" => (),
            _ => return false,
        }
    }
    true
}

pub(super) fn can_repair(graph: &Value, node: &str) -> bool {
    target(graph, node, "actionable_failure") == Some("repair")
}

pub(super) fn next<'a>(graph: &'a Value, node: &'a str) -> Option<&'a str> {
    match node {
        "outcome_review" => None,
        "reproduce" => target(graph, node, "reproduced"),
        "review" => edges(graph, node).next()?["target"].as_str(),
        "acceptance" | "maintainability" => {
            let mut branches = edges(graph, "review");
            if branches.next()?["target"] == node {
                branches.next()?["target"].as_str()
            } else {
                Some("review_join")
            }
        }
        _ => target(graph, node, "pass"),
    }
}
