import io
import json

import pytest

from career_scout import agent_cli


def call(monkeypatch, capsys, op, data, *args, status=0):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(data)))
    code = agent_cli.main(["batch", op, "--input", "-", *args])
    result = json.loads(capsys.readouterr().out)
    assert code == status, result.get("error")
    return result


def test_local_batch(monkeypatch, capsys, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected workspace access")

    monkeypatch.setattr(agent_cli, "AgentState", forbidden)
    doc = {
        "source": "hh",
        "source_id": "a",
        "description": "я" * 3020 + "\nОпыт",
        "source_payload": "SECRET",
        "detail_status": "full",
    }
    page = {
        "status": "ok",
        "result": {"items": [doc, dict(doc, source="habr")], "next_cursor": "next", "total": 4},
    }
    result = call(monkeypatch, capsys, "prepare", page)["result"]
    assert result["next_cursor"] == "next"
    assert "SECRET" not in str(result)
    a, b = result["items"]
    assert max(map(len, a["lines"])) <= 220
    assert a["lines"][-1] == "Опыт"
    assert a["token"] != b["token"]
    path = tmp_path / "answers.json"
    answers = [[b["token"], "unknown", 0, 0], [a["token"], "core", 1, len(a["lines"])]]
    path.write_text(json.dumps(answers))
    args = ("--answers", str(path))
    report = call(monkeypatch, capsys, "verify", page, *args)["result"]
    assert report["items"][0]["requirement"] == "Опыт"
    assert report["items"][1]["source"] == "habr"
    for invalid in [
        answers[:1],
        answers * 2,
        [["SECRET", "out", 1, 0]],
        *[
            [answers[0], [a["token"], *tail]]
            for tail in [("core", True, 0), ("out", 0, 1), ("bad", 1, 0), ("core", 1, 999)]
        ],
    ]:
        path.write_text(json.dumps(invalid))
        err = call(monkeypatch, capsys, "verify", page, *args, status=2)["error"]
        assert "SECRET" not in str(err)
        assert err["code"] == "invalid_batch_answers"
    path.write_text(json.dumps(answers))
    doc["description"] += "changed"
    call(monkeypatch, capsys, "verify", page, *args, status=2)


@pytest.mark.parametrize("bad", [[], [{}], None, {"status": "error"}, [1]])
def test_bad_batch(monkeypatch, capsys, bad):
    assert call(monkeypatch, capsys, "prepare", bad, status=2)["error"]["code"] == "invalid_batch"


def test_batch_boundaries(monkeypatch, capsys):
    docs = [
        {"source": "hh", "source_id": str(i), "description": "test", "detail_status": "full"}
        for i in range(21)
    ]
    call(monkeypatch, capsys, "prepare", docs[:20])
    for invalid in [docs, docs[:1] * 2, [dict(docs[0], detail_status="archived")]]:
        call(monkeypatch, capsys, "prepare", invalid, status=2)
