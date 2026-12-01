"""N2 : vérifications statiques des workflows GitHub Actions."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    # PyYAML lit la clé `on` comme le booléen True (YAML 1.1).
    data["on"] = data.pop(True, data.get("on"))
    return data


def steps(data: dict) -> list[dict]:
    (job,) = data["jobs"].values()
    return job["steps"]


def test_crawl_runs_every_15_minutes_on_speed_b():
    data = load("crawl.yml")
    cron = data["on"]["schedule"][0]["cron"]
    assert len(cron.split()[0].split(",")) == 4  # 4 passages par heure
    assert "workflow_dispatch" in data["on"]
    assert any("--speeds B" in s.get("run", "") for s in steps(data))


def test_daily_runs_at_6h30_utc_on_speeds_a_c():
    data = load("daily.yml")
    assert data["on"]["schedule"][0]["cron"] == "30 6 * * *"
    assert any("--speeds A,C" in s.get("run", "") for s in steps(data))


def test_single_run_at_a_time_shared_group():
    for name in ("crawl.yml", "daily.yml"):
        conc = load(name)["concurrency"]
        assert conc == {"group": "veille", "cancel-in-progress": False}


def test_runs_have_a_timeout():
    for name in ("crawl.yml", "daily.yml", "ci.yml"):
        (job,) = load(name)["jobs"].values()
        assert job["timeout-minutes"] <= 10


def test_secrets_come_from_github_secrets_only():
    for name in ("crawl.yml", "daily.yml"):
        run_step = next(s for s in steps(load(name)) if "crawler.main run" in s.get("run", ""))
        assert run_step["env"] == {
            "TELEGRAM_BOT_TOKEN": "${{ secrets.TELEGRAM_BOT_TOKEN }}",
            "TELEGRAM_CHAT_ID": "${{ secrets.TELEGRAM_CHAT_ID }}",
        }


def test_only_daily_can_write_to_the_repository():
    assert load("crawl.yml")["permissions"] == {"contents": "read"}
    assert load("ci.yml")["permissions"] == {"contents": "read"}
    assert load("daily.yml")["permissions"] == {"contents": "write"}
