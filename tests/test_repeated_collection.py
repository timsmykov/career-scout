"""End-to-end repeated collection through agent_cli with synthetic HH data."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from test_agent_cli import context_input, invoke
from test_campaigns import handler_for, hh_factory

from career_scout import agent_service


def test_repeated_new_runs_reuse_known_full_card_and_replay_receipts(tmp_path, capsys, monkeypatch):
    env = tmp_path / "synthetic.env"
    env.write_text("HH_USER_AGENT=RepeatedCollectionTests\nHH_ACCESS_TOKEN=fake\n")
    limits = tmp_path / "limits.json"
    limits.write_text(json.dumps({"max_requests": 20, "chunk_requests": 10, "max_rounds": 1}))

    context_id = invoke(
        tmp_path, capsys, "context", "create", "--request-id", "context", data=context_input()
    )["result"]["context_id"]
    directions = {
        "Аналитика": ["аналитик данных", "общий запрос"],
        "Данные": ["общий запрос"],
    }
    saved_plan = invoke(
        tmp_path,
        capsys,
        "plan",
        "put",
        "--context",
        context_id,
        "--request-id",
        "plan",
        data={"sources": ["hh"], "per_page": 2, "days": 14, "directions": directions},
    )
    plan = saved_plan["result"]
    assert "queries" not in plan["document"]
    assert plan["document"]["directions"] == directions
    preview = invoke(tmp_path, capsys, "plan", "preview", plan["id"])["result"]
    frozen = preview["effective_plans"][0]
    assert frozen["queries"] == ["аналитик данных", "общий запрос"]
    assert frozen["query_families"] == {
        "аналитик данных": ["Аналитика"],
        "общий запрос": ["Аналитика", "Данные"],
    }
    assert frozen["named_directions"] is True

    ids = ["101"]
    events = []
    factory_calls = []
    state = {"handler": handler_for(ids, [], changed=False)}

    def recording_handler(request):
        if request.url.path == "/vacancies":
            events.append(("search", request.url.params["text"]))
        else:
            events.append(("detail", request.url.path.rsplit("/", 1)[-1]))
        return state["handler"](request)

    def source_factory(run, frozen_plan, budget):
        assert run["mode"] == "new"
        assert frozen_plan["collection_mode"] == "new"
        assert frozen_plan["named_directions"] is True
        assert frozen_plan["source"] == "hh"
        assert Path(run["env_path"]) == env.resolve()
        factory_calls.append(run["id"])
        return hh_factory(env, recording_handler)(frozen_plan, budget)

    monkeypatch.setattr(agent_service, "source_factory", source_factory)

    first_start_args = (
        "run",
        "start",
        "--context",
        context_id,
        "--plan",
        plan["id"],
        "--mode",
        "new",
        "--limits",
        str(limits),
        "--env",
        str(env),
        "--request-id",
        "start-1",
    )
    first_start = invoke(tmp_path, capsys, *first_start_args)
    first = first_start["result"]
    assert first["run_status"] == "queued"
    assert first["report"] is None and first["remaining_requests"] == 20
    assert first["run_id"].startswith("run_")
    assert first["context_id"] == context_id and first["plan_id"] == plan["id"]
    first_execute = invoke(
        tmp_path, capsys, "run", "execute", first["run_id"], "--request-id", "execute-1"
    )
    result1 = first_execute["result"]
    assert result1["run_status"] == "complete", result1
    assert result1["report_origin"] == "collector_snapshot"
    assert result1["report"]["mode"] == "new"
    totals1 = result1["report"]["totals"]
    assert totals1["requests"] == 3 and totals1["pages_saved"] == 2
    assert (totals1["discovered_ids"], totals1["new_ids"], totals1["known_ids"]) == (1, 1, 0)
    assert (totals1["new_descriptions"], totals1["saved_descriptions"]) == (1, 1)
    assert result1["remaining_requests"] == 17
    assert events == [
        ("search", "аналитик данных"),
        ("detail", "101"),
        ("search", "общий запрос"),
    ]
    first_results = invoke(tmp_path, capsys, "run", "results", first["run_id"], "--full")["result"]
    assert first_results["total"] == 1
    item = first_results["items"][0]
    assert (item["source"], item["source_id"]) == ("hh", "101")
    assert item["url"] == "https://hh.ru/vacancy/101"
    assert item["directions"] == ["Аналитика", "Данные"]
    assert "Full requirements" in item["description"]

    workspace = tmp_path / "workspace"
    with closing(sqlite3.connect(workspace / "collector.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        stored_snapshot = dict(
            db.execute("SELECT * FROM snapshots WHERE source='hh' AND source_id='101'").fetchone()
        )
        stored_vacancy = dict(
            db.execute("SELECT * FROM vacancies WHERE source='hh' AND source_id='101'").fetchone()
        )

    ids.append("202")
    state["handler"] = handler_for(ids, [], changed=True)
    first_event_count = len(events)
    second_start_args = (
        "run",
        "start",
        "--context",
        context_id,
        "--plan",
        plan["id"],
        "--mode",
        "new",
        "--limits",
        str(limits),
        "--env",
        str(env),
        "--request-id",
        "start-2",
    )
    second_start = invoke(tmp_path, capsys, *second_start_args)
    second = second_start["result"]
    assert second["run_status"] == "queued"
    assert second["run_id"] != first["run_id"]
    assert second["campaign_id"] != first["campaign_id"]
    assert second["context_id"] == first["context_id"] == context_id
    assert second["plan_id"] == first["plan_id"] == plan["id"]
    second_execute = invoke(
        tmp_path, capsys, "run", "execute", second["run_id"], "--request-id", "execute-2"
    )
    result2 = second_execute["result"]
    assert result2["run_status"] == "complete"
    assert result2["report_origin"] == "collector_snapshot"
    assert result2["report"]["mode"] == "new"
    totals2 = result2["report"]["totals"]
    assert totals2["requests"] == 3 and totals2["pages_saved"] == 2
    assert (totals2["discovered_ids"], totals2["new_ids"], totals2["known_ids"]) == (2, 1, 1)
    assert (totals2["new_descriptions"], totals2["saved_descriptions"]) == (1, 2)
    assert result2["remaining_requests"] == 17
    assert factory_calls == [first["run_id"], second["run_id"]]
    assert events[first_event_count:] == [
        ("search", "аналитик данных"),
        ("detail", "202"),
        ("search", "общий запрос"),
    ]
    assert [value for kind, value in events if kind == "detail"] == ["101", "202"]
    second_results = invoke(tmp_path, capsys, "run", "results", second["run_id"], "--full")[
        "result"
    ]
    assert second_results["total"] == 1
    new_item = second_results["items"][0]
    assert (new_item["source"], new_item["source_id"]) == ("hh", "202")
    assert new_item["url"] == "https://hh.ru/vacancy/202"
    assert new_item["directions"] == ["Аналитика", "Данные"]
    assert "Full requirements" in new_item["description"]

    with closing(sqlite3.connect(workspace / "collector.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        assert (
            dict(
                db.execute(
                    "SELECT * FROM snapshots WHERE source='hh' AND source_id='101'"
                ).fetchone()
            )
            == stored_snapshot
        )
        vacancy_row = db.execute(
            "SELECT * FROM vacancies WHERE source='hh' AND source_id='101'"
        ).fetchone()
        assert dict(vacancy_row) == stored_vacancy
        assert db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM acquisitions").fetchone()[0] == 2
        assert db.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0] == 2
        mode_row = db.execute(
            "SELECT mode FROM campaigns WHERE id=?", (second["campaign_id"],)
        ).fetchone()
        assert mode_row[0] == "new"
        second_items = [
            tuple(row)
            for row in db.execute(
                "SELECT source_id,origin FROM campaign_items "
                "WHERE campaign_id=? ORDER BY source_id",
                (second["campaign_id"],),
            )
        ]
        assert second_items == [("101", "known"), ("202", "new")]

    with closing(sqlite3.connect(workspace / "control.sqlite3")) as db:
        db.row_factory = sqlite3.Row
        stored_runs = {
            row["id"]: (row["campaign_id"], row["mode"])
            for row in db.execute("SELECT id,campaign_id,mode FROM runs")
        }
        assert stored_runs == {
            first["run_id"]: (first["campaign_id"], "new"),
            second["run_id"]: (second["campaign_id"], "new"),
        }

    factory_count = len(factory_calls)
    event_count = len(events)
    assert invoke(tmp_path, capsys, *second_start_args) == second_start
    assert len(factory_calls) == factory_count and len(events) == event_count
    assert (
        invoke(tmp_path, capsys, "run", "execute", second["run_id"], "--request-id", "execute-2")
        == second_execute
    )
    assert len(factory_calls) == factory_count and len(events) == event_count
    receipt = invoke(tmp_path, capsys, "operation", "show", "execute-2")
    assert receipt["result"] == {
        "request_id": "execute-2",
        "status": "finished",
        "operation": "run.execute",
        "receipt": second_execute,
    }
