"""Tests des adaptateurs API de la v1 (une fixture JSON par API, sans réseau)."""

import json

import pytest

from crawler.collectors import get_collector
from crawler.collectors.api.hn_algolia import stories_only
from crawler.collectors.api.reliefweb import build_url
from crawler.collectors.base import UnsupportedSource
from tests.conftest import fixture_text, make_client, make_source
from tests.test_collectors import serve

CASES = [
    # (fixture, URL du registre, titre attendu, URL attendue, morceau attendu dans extra)
    ("ashby", "https://api.ashbyhq.com/posting-api/job-board/openai", "Security Residency",
     "https://jobs.ashbyhq.com/openai/1", "Remote"),
    ("workable", "https://apply.workable.com/api/v1/widget/accounts/ex", "SOC Analyst",
     "https://apply.workable.com/j/AB12", "Dakar, Senegal"),
    ("recruitee", "https://ex.recruitee.com/api/offers/", "Cloud Engineer",
     "https://ex.recruitee.com/o/cloud", "Abidjan"),
    ("remoteok", "https://remoteok.com/api", "DevSecOps Engineer",
     "https://remoteok.com/remote-jobs/1", "Worldwide"),
    ("remotive", "https://remotive.com/api/remote-jobs", "Cloud Security Engineer",
     "https://remotive.com/remote-jobs/devops/1", "Remote (EMEA)"),
    ("hn", "https://hn.algolia.com/api/v1/search_by_date?query=hiring",
     "Ask HN: Who is hiring? (December 2026)", "https://news.ycombinator.com/item?id=42",
     "2026-12-01"),
    ("github", "https://api.github.com/search/issues?q=label:bounty+state:open", "Fix TLS bug",
     "https://github.com/o/r/issues/7", "o/r"),
    ("devpost", "https://devpost.com/api/hackathons", "AI for Africa Hackathon",
     "https://ai4africa.devpost.com/", "Online"),
]


@pytest.mark.parametrize("name, url, title, link, extra", CASES, ids=[c[0] for c in CASES])
async def test_adapter(name, url, title, link, extra):
    handler, seen = serve(fixture_text(f"api/{name}.json"), "application/json")
    async with make_client(handler) as client:
        res = await get_collector("api")(make_source(methode="api", url=url), client)
    assert len(res.items) == 1  # les entrées vides ou masquées sont écartées
    item = res.items[0]
    assert (item.title, item.url) == (title, link)
    assert extra in item.extra


def test_hn_keeps_only_stories():
    assert stories_only("https://hn.algolia.com/api/v1/search_by_date?query=hiring") == \
        "https://hn.algolia.com/api/v1/search_by_date?query=hiring&tags=story"


async def test_reliefweb_needs_appname(monkeypatch):
    monkeypatch.delenv("RELIEFWEB_APPNAME", raising=False)
    handler, _ = serve("{}", "application/json")
    src = make_source(methode="api", url="https://api.reliefweb.int/v2/jobs")
    async with make_client(handler) as client:
        with pytest.raises(UnsupportedSource, match="appname"):
            await get_collector("api")(src, client)


async def test_reliefweb_with_appname(monkeypatch):
    monkeypatch.setenv("RELIEFWEB_APPNAME", "veille-bf")
    handler, seen = serve(fixture_text("api/reliefweb.json"), "application/json")
    src = make_source(methode="api", url="https://api.reliefweb.int/v2/jobs")
    async with make_client(handler) as client:
        res = await get_collector("api")(src, client)
    assert "appname=veille-bf" in seen[0] and "preset=latest" in seen[0]
    item = res.items[0]
    assert item.title == "ICT Officer" and item.url == "https://reliefweb.int/job/1"
    assert "Burkina Faso" in item.extra and "deadline 2027-01-10" in item.extra


def test_reliefweb_url_lists_fields():
    url = build_url("https://api.reliefweb.int/v2/training", "x")
    assert url.count("fields%5Binclude%5D%5B%5D=") == 6


async def test_devpost_adds_default_filters():
    handler, seen = serve(json.dumps({"hackathons": []}), "application/json")
    src = make_source(methode="api", url="https://devpost.com/api/hackathons")
    async with make_client(handler) as client:
        await get_collector("api")(src, client)
    assert "status%5B%5D=open" in seen[0] or "status[]=open" in seen[0]
