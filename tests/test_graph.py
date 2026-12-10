from pathlib import Path

import pytest
from pydantic import ValidationError
from sdlc_graph.graph import Condition, WorkflowGraph, load_graph

WORKFLOWS = Path(__file__).parents[1] / "workflows"


def demo_graph() -> WorkflowGraph:
    return load_graph(WORKFLOWS / "demo.yaml")


def test_demo_round_trip_preserves_fork_order_and_first_match():
    graph = WorkflowGraph.model_validate_json(demo_graph().model_dump_json())
    assert [edge.target for edge in graph.transitions("develop", {})] == [
        "implement_application",
        "implement_configuration",
    ]
    context = {
        "nodes": {
            "architecture_review": {"passed": False},
            "security_review": {"passed": False},
        }
    }
    assert graph.transitions("review_join", context)[0].target == "revise_design"
    context["nodes"]["architecture_review"]["passed"] = True
    assert graph.transitions("review_join", context)[0].target == "revise_security"
    context["nodes"]["security_review"]["passed"] = True
    assert graph.transitions("review_join", context)[0].target == "package"


@pytest.mark.parametrize(
    "missing", [{}, {"passed": None}, {"passed": 1}, {"passed": "true"}]
)
def test_release_requires_literal_approval(missing):
    graph = demo_graph()
    assert graph.transitions("approve", {"output": missing})[0].target == "rejected"
    assert (
        graph.transitions(
            "review_join",
            {
                "nodes": {
                    "architecture_review": {"passed": True},
                    "security_review": missing,
                }
            },
        )[0].target
        == "review_failed"
    )


def test_conditions_distinguish_null_absent_and_boolean_numbers():
    eq = Condition(path="output.data", op="eq", value=None)
    missing = Condition(path="output.data", op="exists", value=False)
    assert not eq.matches({"output": {}})
    assert missing.matches({"output": {}})
    assert eq.matches({"output": {"data": None}})
    assert not missing.matches({"output": {"data": None}})
    assert not Condition(path="data", op="gte", value=1).matches({"data": True})


def test_invalid_approval_timeout_is_rejected():
    data = demo_graph().model_dump()
    data["nodes"]["approve"]["params"]["timeout_seconds"] = True
    with pytest.raises(ValidationError, match="positive integer"):
        WorkflowGraph.model_validate(data)


def test_fork_rejects_external_entry_to_parallel_branch():
    data = demo_graph().model_dump()
    data["edges"].insert(
        0,
        {
            "source": "requirements",
            "target": "implement_application",
            "condition": {"path": "input.skip", "op": "eq", "value": True},
        },
    )
    with pytest.raises(ValidationError, match="external edge enters fork"):
        WorkflowGraph.model_validate(data)
