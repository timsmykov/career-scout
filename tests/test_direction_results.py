"""Run result provenance from synthetic collector campaigns, without network access."""

from contextlib import closing
from types import SimpleNamespace

import httpx
import pytest
from test_campaigns import handler_for, hh_factory
from test_sources import client, html_card, listing

from career_scout.agent_models import SearchPlanInput
from career_scout.agent_results import collection_results
from career_scout.campaigns import Campaigns
from career_scout.storage import Store


@pytest.fixture
def collected(tmp_path):
    path = tmp_path / "collector.sqlite3"
    env = tmp_path / "test.env"
    env.write_text("HH_USER_AGENT=ResultsTests\nHH_ACCESS_TOKEN=fake\n")

    def hh(req):
        ids = [] if req.url.params.get("text") == "other" else ["1"]
        return handler_for(ids, [])(req)

    def habr(req):
        if req.url.path.endswith("/vacancies"):
            return httpx.Response(200, json=listing("habr", 0, [1], total=1))
        return httpx.Response(200, text=html_card(1))

    def factory(plan, budget):
        if plan["source"] == "hh":
            return hh_factory(env, hh)(plan, budget)
        return client("habr", tmp_path, habr, max_requests=budget)

    def plan(source, queries):
        frozen = SearchPlanInput(sources=[source], queries=queries, per_page=2).compile()[0]
        frozen["publication_start"] = None
        return frozen

    with closing(Store(path)) as store:
        campaigns = Campaigns(store)
        legacy = [plan("hh", ["other"])]
        old = campaigns.create_frozen(legacy, "initial")
        result = campaigns.drive(old, hh_factory(env, handler_for(["1"], [])), chunk_requests=10)
        assert result["status"] == "complete"
        frozen = []
        for source, groups in [
            (
                "hh",
                {
                    "Разработка": ["shared"],
                    "Аналитика": ["shared", "second"],
                    "Данные": ["second"],
                    "Чужое": ["other"],
                },
            ),
            ("habr", {"manual": ["other"]}),
        ]:
            entry = SearchPlanInput.model_validate(
                {"sources": [source], "directions": groups, "per_page": 2}
            ).compile()[0]
            entry["publication_start"] = None
            frozen.append(entry)
        cid = campaigns.create_frozen(frozen, "initial")
        assert campaigns.drive(cid, factory, chunk_requests=10)["status"] == "complete"
        run = {"collector": path, "campaign_id": cid, "frozen": frozen}
        old_run = {"collector": path, "campaign_id": old, "frozen": legacy}
        runs = {cid: run, old: old_run}
        yield SimpleNamespace(run=runs.__getitem__), campaigns, cid, old


@pytest.mark.parametrize("full", [False, True])
def test_directions_are_unique_and_scoped_to_campaign_and_source(collected, full):
    state, campaigns, cid, _ = collected
    first = collection_results(state, cid, limit=1, full=full)
    assert first["total"] == 2
    second = collection_results(state, cid, limit=1, cursor=first["next_cursor"], full=full)
    assert second["next_cursor"] is None
    rows = first["items"] + second["items"]
    assert [(r["source"], r["source_id"], r["directions"]) for r in rows] == [
        ("hh", "1", ["Разработка", "Аналитика", "Данные"]),
        ("habr", "1", ["manual"]),
    ]
    snapshots = campaigns.export(cid)["vacancies"]
    assert all("directions" not in row for row in snapshots)
    if full:
        assert [{k: v for k, v in row.items() if k != "directions"} for row in rows] == snapshots


@pytest.mark.parametrize("missing_families", [False, True])
def test_legacy_results_are_unchanged(collected, missing_families):
    state, campaigns, _, old = collected
    snapshots = campaigns.export(old)["vacancies"]
    assert len(snapshots) == 1
    keys = ("source", "source_id", "title", "company", "url", "published_at", "attributes")
    if missing_families:
        state.run(old)["frozen"][0].pop("query_families")
    assert collection_results(state, old, full=True)["items"] == snapshots
    assert collection_results(state, old)["items"] == [{k: snapshots[0].get(k) for k in keys}]
