import httpx

from crawler.probe import probe, to_markdown
from tests.conftest import make_client, make_source


async def test_probe_reports_ok_and_errors():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /interdit\n")
        return httpx.Response(200, text="<main><p>Appel à candidatures</p></main>")

    sources = [make_source(id="ok", url="https://ex.org/page"),
               make_source(id="robots", url="https://ex.org/interdit"),
               make_source(id="mail", methode="mail")]
    async with make_client(handler) as client:
        results = await probe(sources, client, {})
    by_id = {r.source_id: r for r in results}
    assert by_id["ok"].ok and by_id["ok"].preview == "Appel à candidatures"
    assert not by_id["robots"].ok and "robots" in by_id["robots"].status
    assert not by_id["mail"].ok
    table = to_markdown(results)
    assert "| `ok` | ✅ ok | 1 |" in table


async def test_probe_empty_page_is_an_error():
    def handler(request):
        return httpx.Response(200, text="<html><body><script>x</script></body></html>")

    async with make_client(handler) as client:
        (r,) = await probe([make_source()], client, {})
    assert not r.ok and r.status == "zone utile vide"


def test_annotation_lists_every_result_on_one_line():
    from crawler.probe import ProbeResult, to_annotation

    text = to_annotation([ProbeResult("a", True, "ok", 3), ProbeResult("b", False, "HTTP 403")])
    assert text.startswith("::notice title=Probe des sources::1/2 sources OK%0A")
    assert "ÉCHEC b : HTTP 403 (0 lignes)" in text and "\n" not in text
