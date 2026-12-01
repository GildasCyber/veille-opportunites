from datetime import UTC, datetime, timedelta

from crawler.scheduler import is_due, select_sources
from tests.conftest import make_source

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def test_never_checked_is_due():
    assert is_due(make_source(frequence_min=30), None, NOW)


def test_due_after_frequency_with_slack():
    src = make_source(frequence_min=15)
    assert is_due(src, NOW - timedelta(minutes=13), NOW)  # run cron un peu en avance
    assert not is_due(src, NOW - timedelta(minutes=5), NOW)


def test_select_by_speed_and_priority():
    sources = [make_source(id="b0", vitesse="B", priorite="v0"),
               make_source(id="a0", vitesse="A", priorite="v0"),
               make_source(id="b1", vitesse="B", priorite="v1")]
    chosen = select_sources(sources, {}, NOW, ["B"], ["v0"])
    assert [s.id for s in chosen] == ["b0"]


def test_only_and_force():
    sources = [make_source(id="x", priorite="v2"), make_source(id="y")]
    last = {"x": NOW, "y": NOW}
    assert [s.id for s in select_sources(sources, last, NOW, ["B"], ["v0"], only=["x"])] == ["x"]
    assert select_sources(sources, last, NOW, ["B"], ["v0"]) == []
    assert [s.id for s in select_sources(sources, last, NOW, ["B"], ["v0"], force=True)] == ["y"]


def test_methods_without_collector_are_skipped():
    from datetime import UTC, datetime

    from crawler.scheduler import select_sources
    from tests.conftest import make_source

    srcs = [make_source(id="a"), make_source(id="b", methode="navigateur")]
    now = datetime(2026, 12, 1, tzinfo=UTC)
    chosen = select_sources(srcs, {}, now, ["B"], ["v0"], supported={"html"})
    assert [s.id for s in chosen] == ["a"]
    # Un test manuel (--source) garde la source, pour voir le message d'erreur.
    chosen = select_sources(srcs, {}, now, ["B"], ["v0"], only=["b"], supported={"html"})
    assert [s.id for s in chosen] == ["b"]
