import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator
from pydantic import ValidationError
from test_agent_cli import context_input, invoke

from career_scout.agent_models import SearchPlanInput


def test_directions_round_trip_and_freeze():
    groups = {"Язык и текст": ["z", "a", "z"], "編集": ["b", "z"]}
    plan = SearchPlanInput(sources=["hh", "habr"], directions=groups)
    document = plan.model_dump(mode="json")
    assert "queries" not in document
    assert document["directions"] == groups
    restored = SearchPlanInput.model_validate_json(plan.model_dump_json())
    assert restored == plan
    for frozen in restored.compile("new"):
        assert frozen["queries"] == ["z", "a", "b"]
        assert frozen["query_families"] == {
            "z": ["Язык и текст", "編集"],
            "a": ["Язык и текст"],
            "b": ["編集"],
        }
        assert frozen["filter_policy"]["domain_terms"] == []
        assert frozen["filter_policy"]["max_required_years"] is None


def test_config_hash_includes_labels_order_and_plan_kind():
    def key(**fields):
        return SearchPlanInput(sources=["hh"], **fields).compile()[0]["config_hash"]

    assert key(directions={"a": ["q"]}) != key(directions={"b": ["q"]})
    assert key(directions={"agent": ["q"]}) != key(queries=["q"])
    assert key(directions={"a": ["q"], "b": ["q"]}) != key(directions={"b": ["q"], "a": ["q"]})


def test_flat_plan_compatibility():
    plan = SearchPlanInput(sources=["hh"], queries=["a", "b", "a"])
    document = plan.model_dump(mode="json")
    assert "directions" not in document
    assert document["queries"] == ["a", "b", "a"]
    frozen = SearchPlanInput.model_validate(document).compile()[0]
    assert frozen["query_families"] == {"a": ["manual"], "b": ["manual"]}
    assert (
        frozen["config_hash"] == "ca0e059afb9347e333865f8686c93b9dd9db6aeb3f177c553fc2c59bba2129f4"
    )


@pytest.mark.parametrize(
    "fields",
    [
        {},
        {"queries": []},
        {"queries": [" "]},
        {"directions": {}},
        {"queries": ["a"], "directions": {"x": ["a"]}},
        {"queries": [], "directions": {"x": ["a"]}},
        {"queries": ["a"], "directions": None},
        {"directions": {"": ["a"]}},
        {"directions": {" \t": ["a"]}},
        {"directions": {"x" * 501: ["a"]}},
        {"directions": {"x": []}},
        {"directions": {"x": [" "]}},
        {"directions": {"x": ["a" * 2001]}},
        {"directions": {"x": ["a"] * 1001}},
    ],
)
def test_invalid_inputs_rejected_by_model_and_schema(fields):
    document = {"sources": ["hh"], **fields}
    with pytest.raises(ValidationError):
        SearchPlanInput.model_validate(document)
    schema = json.loads(Path("schemas/agent-plan.schema.json").read_text())
    assert not Draft202012Validator(schema).is_valid(document)


def test_query_limit_applies_across_directions_before_deduplication():
    groups = {"x": ["a"] * 999, "y": ["a"]}
    assert SearchPlanInput(sources=["hh"], directions=groups).compile()[0]["queries"] == ["a"]
    groups["y"].append("a")
    with pytest.raises(ValidationError):
        SearchPlanInput(sources=["hh"], directions=groups)


def test_put_and_preview_named_plan(tmp_path, capsys):
    context = invoke(
        tmp_path, capsys, "context", "create", "--request-id", "ctx", data=context_input()
    )
    args = ("plan", "put", "--context", context["result"]["context_id"], "--request-id", "put")
    data = {"sources": ["hh"], "directions": {"音楽": ["b", "a"], "Art": ["a", "c"]}}
    saved = invoke(tmp_path, capsys, *args, data=data)
    assert invoke(tmp_path, capsys, *args, data=data) == saved
    reordered = {**data, "directions": dict(reversed(data["directions"].items()))}
    conflict = invoke(tmp_path, capsys, *args, data=reordered)
    assert conflict["error"]["code"] == "request_id_conflict"
    document = saved["result"]["document"]
    assert "queries" not in document
    schema = json.loads(Path("schemas/agent-plan.schema.json").read_text())
    Draft202012Validator(schema).validate(document)
    preview = invoke(tmp_path, capsys, "plan", "preview", saved["result"]["id"])
    frozen = preview["result"]["effective_plans"][0]
    assert frozen["queries"] == ["b", "a", "c"]
    assert frozen["query_families"]["a"] == ["音楽", "Art"]
