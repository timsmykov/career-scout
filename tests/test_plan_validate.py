import io
import json
import socket

import pytest

from career_scout import agent_cli


def test_validate_previews_without_workspace_or_network(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))

    def forbidden(*args, **kwargs):
        pytest.fail("unexpected workspace or network access")

    monkeypatch.setattr(agent_cli, "AgentState", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    path = tmp_path / "plan.json"
    plan = {"sources": ["habr", "hh"], "queries": ["аналитик", "инженер"], "days": 7}
    path.write_text(json.dumps(plan))
    assert agent_cli.main(["plan", "validate", "--input", str(path)]) == 0
    response = json.loads(capsys.readouterr().out)
    assert response["status"] == "ok" and response["schema_version"] == 1
    assert "operation_id" not in response
    result = response["result"]
    assert result["network_calls"] == 0
    assert result["free_text_preferences_applied"] is False
    effective = result["effective_plans"]
    assert [item["source"] for item in effective] == plan["sources"]
    for item in effective:
        assert item["queries"] == plan["queries"]
        assert item["lookback_days"] == 7
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_text() == json.dumps(plan)


def test_validate_discovery(capsys):
    for args in (["schema", "--name", "plan"], ["version"]):
        assert agent_cli.main(args) == 0
        result = json.loads(capsys.readouterr().out)["result"]
        assert result["capabilities"]["plan_validate"] is True
        if args[0] == "schema":
            assert "plan.validate" in result["operations"]


@pytest.mark.parametrize(
    "text, code",
    [
        ('{"sources":["hh"],"queries":["SECRET"],"days":0}', "invalid_input"),
        ('{"sources":["hh"],"queries":["ok"],"SECRET":true}', "invalid_input"),
        ('{"sources":["hh"],"queries":["ok"],"source_options":{"SECRET":{}}}', "invalid_input"),
        ('{"queries":["SECRET"],"queries":[]}', "input_unreadable_or_invalid_json"),
    ],
)
def test_validate_rejects_private_input(text, code, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(text))
    assert agent_cli.main(["plan", "validate", "--input", "-"]) == 2
    captured = capsys.readouterr()
    assert not captured.err and "SECRET" not in captured.out
    response = json.loads(captured.out)
    assert response["status"] == "error" and response["result"] is None
    assert response["error"]["code"] == code
    assert response["error"]["outcome"] == "not_started"
