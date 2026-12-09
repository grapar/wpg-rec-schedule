"""Crawler tests with a fake site shaped like winnipeg.ca."""

from scraper import fetch

CFG = {
    "start_pages": ["https://www.winnipeg.ca/recreation-leisure/fitness-leisure-centres"],
    "facility_path_prefix": "/recreation-leisure/",
    "exclude_link_patterns": ["leisure guide", "\\bfees?\\b"],
    "exclude_page_patterns": ["/registration"],
}

PAGES = {
    "https://www.winnipeg.ca/recreation-leisure/fitness-leisure-centres": """
      <html><body><nav><a href="/recreation-leisure/registration">Register</a></nav>
      <main><h1>Fitness and leisure centres</h1>
        <a href="/recreation-leisure/fitness-leisure-centres/cindy-klassen">Cindy Klassen Recreation Complex</a>
        <a href="/recreation-leisure/fitness-leisure-centres/tommy-prince">Sergeant Tommy Prince Place</a>
        <a href="https://example.com/elsewhere">Off-site</a>
        <h2>Leisure guide</h2><a href="/media/1000">Leisure Guide (PDF, 9MB)</a>
      </main></body></html>""",
    "https://www.winnipeg.ca/recreation-leisure/fitness-leisure-centres/cindy-klassen": """
      <html><body><main><h1>Cindy Klassen Recreation Complex</h1>
        <p>999 Sargent Avenue</p>
        <a href="/media/4564">Fall September 8 - December 19, 2026 (PDF, 41KB)</a>
        <a href="/media/4999">Admission fees (PDF, 20KB)</a>
      </main></body></html>""",
    "https://www.winnipeg.ca/recreation-leisure/fitness-leisure-centres/tommy-prince": """
      <html><body><main><h1>Sergeant Tommy Prince Place</h1><p>No schedule yet.</p></main></body></html>""",
}


class FakeResp:
    def __init__(self, text):
        self.text = text
        self.headers = {"content-type": "text/html"}


class FakeFetcher:
    def __init__(self):
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        return FakeResp(PAGES[url])


def test_crawl():
    f = FakeFetcher()
    facs = fetch.crawl(CFG, f, log=lambda *a: None)
    assert [x.name for x in facs] == ["Cindy Klassen Recreation Complex"]
    ck = facs[0]
    assert [s.url for s in ck.schedules] == ["https://www.winnipeg.ca/media/4564"]
    assert ck.address == "999 Sargent Avenue"
    assert not any("registration" in c or "example.com" in c for c in f.calls)
