"""N2 : vérifications statiques des workflows GitHub Actions."""

import json
from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def load(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    # PyYAML lit la clé `on` comme le booléen True (YAML 1.1).
    data["on"] = data.pop(True, data.get("on"))
    return data


def steps(data: dict, job: str | None = None) -> list[dict]:
    jobs = data["jobs"]
    return jobs[job or next(iter(jobs))]["steps"]


def test_crawl_runs_every_15_minutes_on_speed_b():
    data = load("crawl.yml")
    cron = data["on"]["schedule"][0]["cron"]
    assert len(cron.split()[0].split(",")) == 4  # 4 passages par heure
    assert "workflow_dispatch" in data["on"]
    assert any("--speeds B" in s.get("run", "") for s in steps(data))


def test_daily_runs_at_6h31_utc_on_speeds_a_c():
    data = load("daily.yml")
    assert data["on"]["schedule"][0]["cron"] == "31 6 * * *"
    assert any("--speeds A,C" in s.get("run", "") for s in steps(data))


def test_single_run_at_a_time_shared_group():
    for name, job in (("crawl.yml", "crawl"), ("daily.yml", "daily")):
        conc = load(name)["jobs"][job]["concurrency"]
        assert conc == {"group": "veille", "cancel-in-progress": False}


def test_runs_have_a_timeout():
    for name in ("crawl.yml", "daily.yml", "ci.yml", "pages.yml"):
        for job in load(name)["jobs"].values():
            if "uses" in job:  # appel d'un autre workflow : sa durée est limitée là-bas
                continue
            assert job["timeout-minutes"] <= 20


def test_crawl_relaunches_itself_unless_disabled():
    data = load("crawl.yml")
    relaunch = data["jobs"]["relaunch"]
    assert relaunch["needs"] == "crawl"
    assert "CRAWL_CHAIN != 'off'" in relaunch["if"]
    assert relaunch["permissions"] == {"actions": "write"}
    assert any("gh workflow run crawl.yml" in s.get("run", "") for s in relaunch["steps"])
    sleep = next(s for s in relaunch["steps"] if s.get("run", "").startswith("sleep"))
    assert 600 <= int(sleep["run"].split()[1]) <= 840  # un run toutes les 15 min environ


def test_daily_revives_the_crawl_chain():
    assert any("gh workflow run crawl.yml" in s.get("run", "") for s in steps(load("daily.yml")))


# Variables d'environnement qui ne sont pas des secrets (navigateur à utiliser).
PUBLIC_SETTINGS = {"BROWSER_CHANNEL"}


def test_secrets_come_from_github_secrets_only():
    for name in ("crawl.yml", "daily.yml"):
        run_step = next(s for s in steps(load(name)) if "crawler.main run" in s.get("run", ""))
        # Chaque variable sensible vient d'un secret du même nom, jamais d'une valeur en clair.
        assert {"TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"} <= set(run_step["env"])
        for key, value in run_step["env"].items():
            if key in PUBLIC_SETTINGS:  # réglage public, pas un secret
                assert "secrets." not in str(value)
                continue
            assert value == f"${{{{ secrets.{key} }}}}"


def test_only_daily_can_write_to_the_repository():
    assert load("crawl.yml")["permissions"] == {"contents": "read"}
    assert load("ci.yml")["permissions"] == {"contents": "read"}
    assert load("daily.yml")["permissions"]["contents"] == "write"


def test_daily_sends_the_digest_with_secrets():
    step = next(s for s in steps(load("daily.yml")) if "crawler.main digest" in s.get("run", ""))
    assert step["env"]["TELEGRAM_BOT_TOKEN"] == "${{ secrets.TELEGRAM_BOT_TOKEN }}"


def test_crawl_chain_starts_daily_when_github_schedule_is_silent():
    relaunch = load("crawl.yml")["jobs"]["relaunch"]
    step = next(s for s in relaunch["steps"] if "daily.yml" in s.get("run", ""))
    assert "gh workflow run daily.yml" in step["run"]
    assert "0631" in step["run"]  # pas avant l'heure prévue du résumé
    assert relaunch["permissions"]["actions"] == "write"


def test_dashboard_published_after_each_run():
    for name, job in (("crawl.yml", "crawl"), ("daily.yml", "daily")):
        pages = load(name)["jobs"]["pages"]
        assert pages["uses"] == "./.github/workflows/pages.yml" and pages["needs"] == job
        assert pages["permissions"]["pages"] == "write"


def test_pages_workflow_never_breaks_the_crawl():
    data = load("pages.yml")
    publish = data["jobs"]["publish"]
    assert publish["continue-on-error"] is True
    assert any("crawler.main dashboard" in s.get("run", "") for s in publish["steps"])
    # Pas de secret : la page est publique.
    assert "secrets" not in json.dumps(data)
    # La page de test (docs/) est republiée dès qu'elle change sur main.
    assert data["on"]["push"]["paths"] == ["docs/**"]


def test_browser_sources_use_preinstalled_chrome():
    for name in ("crawl.yml", "daily.yml", "probe.yml"):
        all_steps = steps(load(name))
        assert any(s.get("run") == 'pip install ".[browser]"' for s in all_steps)
        step = next(s for s in all_steps if "crawler.main" in s.get("run", ""))
        assert step["env"]["BROWSER_CHANNEL"] == "chrome"


def test_jobs_that_never_push_do_not_keep_the_token():
    for name in ("ci.yml", "crawl.yml", "pages.yml", "probe.yml"):
        for job in load(name)["jobs"].values():
            for step in job.get("steps", []):
                if step.get("uses", "").startswith("actions/checkout"):
                    assert step["with"]["persist-credentials"] is False, name


def test_dependabot_watches_actions_and_python():
    cfg = yaml.safe_load((WORKFLOWS.parent / "dependabot.yml").read_text(encoding="utf-8"))
    assert {u["package-ecosystem"] for u in cfg["updates"]} == {"github-actions", "pip"}


def test_relaunch_retries_github_api_calls():
    relaunch = load("crawl.yml")["jobs"]["relaunch"]
    for step in relaunch["steps"]:
        script = step.get("run", "")
        if "gh " not in script:
            continue
        assert "retry()" in script and "10 30 60" in script
        calls = [ln for ln in script.splitlines() if "gh run list" in ln or "gh workflow run" in ln]
        assert calls and all("retry gh" in ln for ln in calls)


def test_relaunch_checks_the_new_run_actually_started():
    relaunch = load("crawl.yml")["jobs"]["relaunch"]
    step = next(s for s in relaunch["steps"] if "gh workflow run crawl.yml" in s.get("run", ""))
    script = step["run"]
    assert "startup_failure" in script and "sleep 60" in script
    assert "for attempt in 1 2 3" in script
    assert relaunch["timeout-minutes"] >= 20
