from datetime import date

from crawler.collectors.base import Item
from crawler.detect import (
    compare,
    extract_zone,
    fingerprint,
    items_to_text,
    normalize_line,
    normalize_text,
)

TODAY = date(2026, 12, 1)

PAGE = """<html><head><script>var x=1;</script></head><body>
<header>Logo</header><nav>Accueil | Offres</nav>
<main><h1>Bootcamp cloud</h1><div id="status"><p>Applications closed</p></div>
<p>Next cohort: January 2027</p></main>
<footer>© 2026 Exemple</footer></body></html>"""


def test_extract_zone_with_selector():
    assert extract_zone(PAGE, "#status") == "Applications closed"


def test_extract_zone_fallback_uses_main_and_strips_noise():
    text = extract_zone(PAGE)
    assert "Bootcamp cloud" in text
    assert "Logo" not in text and "Accueil" not in text and "var x" not in text


def test_extract_zone_selector_without_match_falls_back():
    assert "Bootcamp cloud" in extract_zone(PAGE, ".absent")


def test_extract_zone_body_when_no_main():
    assert extract_zone("<html><body><p>Seul texte</p></body></html>") == "Seul texte"


def test_normalize_spaces_and_empty_lines():
    assert normalize_text("  a   b \n\n\t c  ", TODAY) == "a b\nc"


def test_normalize_today_date_and_counters():
    line = normalize_line("Mis à jour le 1 décembre 2026 — 60 000 candidatures, 1,234 views",
                          TODAY)
    assert "2026" not in line
    assert "<DATE_DU_JOUR>" in line
    assert "60 000" not in line and "1,234" not in line


def test_normalize_keeps_other_dates_and_years():
    """Une date limite ou une année de cohorte est une vraie information : on la garde."""
    line = normalize_line("Deadline: 15 January 2027", TODAY)
    assert line == "Deadline: 15 January 2027"


def test_normalize_relative_time_and_copyright():
    assert normalize_line("Posted 3 hours ago", TODAY) == "Posted <RELATIF>"
    assert normalize_line("© 2026 Exemple", TODAY) == "Exemple"


def test_first_capture_is_reference_without_alert():
    change = compare(None, "contenu")
    assert change.first_seen and not change.should_alert


def test_same_content_no_change():
    change = compare("a\nb", "a\nb")
    assert not change.changed and not change.should_alert


def test_counter_change_is_not_a_change():
    before = normalize_text("Bootcamp\n1 200 applicants", TODAY)
    after = normalize_text("Bootcamp\n1 350 applicants", TODAY)
    assert not compare(before, after).changed


def test_change_inside_zone_is_detected():
    before = normalize_text(extract_zone(PAGE, "#status"), TODAY)
    after_page = PAGE.replace("Applications closed", "Applications open — apply now")
    after = normalize_text(extract_zone(after_page, "#status"), TODAY)
    change = compare(before, after, ["apply", "applications open"])
    assert change.should_alert
    assert change.added == ["Applications open — apply now"]
    assert change.opened == ["apply", "applications open"]  # passage fermé -> ouvert


def test_change_outside_zone_is_ignored():
    before = normalize_text(extract_zone(PAGE, "#status"), TODAY)
    after_page = PAGE.replace("Next cohort: January 2027", "Next cohort: June 2027")
    after = normalize_text(extract_zone(after_page, "#status"), TODAY)
    assert not compare(before, after).changed


def test_trigger_word_already_present_is_not_an_opening():
    change = compare("apply here\nold", "apply here\nnew")
    assert change.opened == []
    assert change.should_alert  # une nouvelle ligne reste un changement


def test_trigger_word_matches_whole_word_only():
    assert compare("rien", "applying soon", ["apply"]).opened == []


def test_only_removed_lines_do_not_alert():
    change = compare("offre A\noffre B", "offre A")
    assert change.changed and not change.should_alert
    assert change.removed == ["offre B"]


def test_items_order_does_not_matter():
    a = items_to_text([Item("X", "u1"), Item("Y", "u2")])
    b = items_to_text([Item("Y", "u2"), Item("X", "u1"), Item("X", "u1")])
    assert fingerprint(a) == fingerprint(b)


def test_new_item_is_the_added_line():
    before = items_to_text([Item("X", "u1")])
    after = items_to_text([Item("X", "u1"), Item("Cloud Intern", "u2", "Remote")])
    assert compare(before, after).added == ["Cloud Intern | Remote | u2"]


def test_excerpt_is_truncated():
    change = compare("a", "\n".join(f"ligne numéro {i}" for i in range(100)))
    text = change.excerpt(60)
    assert len(text) < 120
    assert text.endswith("lignes)")


def test_url_only_lines_are_dropped():
    text = ("https://cdn.example.com/app.js\n//static.example.com/x\n"
            "/v2/global/en/sign-in.html\nApply now")
    assert normalize_text(text, TODAY) == "Apply now"
    assert normalize_line("Voir https://ex.org pour postuler", TODAY) == \
        "Voir https://ex.org pour postuler"


def test_id_like_lines_are_dropped():
    text = "654c6aaa25ad4751986d2b4fdcf3da6f-b7d405fc-078f\nMicrosoft Datacenter Academy\n2027"
    assert normalize_text(text, TODAY) == "Microsoft Datacenter Academy\n2027"


def test_today_date_does_not_eat_a_longer_date():
    today = date(2026, 12, 5)
    line = "Application deadline: 15 December 2026, opened 5 December 2026"
    assert normalize_line(line, today) == (
        "Application deadline: 15 December 2026, opened <DATE_DU_JOUR>")
    assert normalize_line("2026-12-05", today) == "<DATE_DU_JOUR>"
