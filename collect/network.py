"""Bounded requests and parsing shared by the source adapters."""

import ipaddress
import json
import re
import socket
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

USER_AGENT = "AICompetitionCalendar/1.0 (public event discovery)"
MAX_BYTES = 4_000_000
RETIRED_SOCIAL = {"x.com": "X", "twitter.com": "X", "t.co": "X"}
RETIRED_BOARDS = {
    "rise.snu.ac.kr": "서울대 ANCHOR",
    "kubic.kmu.ac.kr": "계명대 창업지원단",
}
RETIRED_HOSTS = (*RETIRED_BOARDS, *RETIRED_SOCIAL)


def comparison_source(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    repo = r"/(?:brave-people|chanyeong-dev)/dev-event(?:/|\.git$|$)"
    return host in {"devevent.app", "dev-event.vercel.app"} or host.endswith(".devevent.app") or (
        host in {"github.com", "raw.githubusercontent.com", "codeload.github.com", "api.github.com"}
        and re.match(repo, parsed.path.lower().removeprefix("/repos")) is not None
    )


def excluded_source(url):
    """Exclude retired sources from new requests without invalidating historical records."""
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in RETIRED_HOSTS) or comparison_source(url)


def index_only_source(url):
    """Search-index citations are allowed; do not request this host directly."""
    try:
        host = (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    return host == "genrank.com" or host.endswith(".genrank.com")


def canonical(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("expected a public HTTPS URL")
    if parsed.port not in (None, 443):
        raise ValueError("expected the standard HTTPS port")
    host = parsed.hostname.lower()
    if host == "www.devpost.com":
        host = "devpost.com"
    path = parsed.path.rstrip("/") or "/"
    if host == "www.akbc.ws" and parsed.path == "/2027/shared-task/":
        # The undelimited URL serves the 2026 edition, not a redirect.
        path = parsed.path
    query = ""
    if host in {"m.kwater.or.kr", "www.kwater.or.kr"} and path == "/kiwe/news/notiView.do":
        params = parse_qs(parsed.query)
        query = urlencode({key: params[key][0] for key in ("brdId", "s_mid", "seq") if key in params})
        host = "m.kwater.or.kr"
    elif host in {"www.bizinfo.go.kr", "bizinfo.go.kr"} and path == "/sii/siia/selectSIIA200Detail.do":
        notice = parse_qs(parsed.query).get("pblancId", [""])[0]
        if not re.fullmatch(r"PBLN_\d+", notice):
            raise ValueError("missing public business notice ID")
        host, query = "www.bizinfo.go.kr", urlencode({"pblancId": notice})
    elif host in {"www.k-startup.go.kr", "k-startup.go.kr"} and path == "/web/contents/bizpbanc-ongoing.do":
        params = parse_qs(parsed.query)
        notice = params.get("pbancSn", [""])[0]
        if notice or params.get("schM") == ["view"]:
            if not re.fullmatch(r"\d+", notice):
                raise ValueError("missing public startup notice ID")
            query = urlencode({"schM": "view", "pbancSn": notice})
        host = "www.k-startup.go.kr"
    elif host.endswith(".ac.kr"):
        path = re.sub(r"(?:;|%3b)(?:cms_)?jsessionid(?:=|%3d)[^/]*", "", path, flags=re.I)
        params = parse_qs(parsed.query)
        identity = ("articleNo", "bbsidx", "nttId", "wr_id")
        if any(key in params for key in identity):
            query = urlencode({key: params[key][0] for key in (*identity, "mode", "md", "bo_table") if key in params})
    elif host == "www.kps.co.kr" and re.fullmatch(r"/web/Board/\d+/detailView\.do", path):
        if menu := parse_qs(parsed.query).get("menu"):
            query = urlencode({"menu": menu[0]})
    if ":" in host:
        host = f"[{host}]"
    return urlunsplit(("https", host, path, query, ""))


def public(url):
    canonical(url)
    if excluded_source(url):
        raise ValueError("source is excluded from collection")
    if index_only_source(url):
        raise ValueError("source is search-index only")
    host = urlsplit(url).hostname
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(entry[4][0]).is_global for entry in addresses):
        raise ValueError("expected a public address")


class PublicRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, newurl):
        public(newurl)
        return super().redirect_request(request, fp, code, message, headers, newurl)


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(url, *, payload=None, headers=None, timeout=12):
    public(url)
    request_headers = {"User-Agent": USER_AGENT, "Accept": "application/json,text/html;q=0.9"}
    if headers:
        request_headers.update(headers)
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode()
        request_headers["Content-Type"] = "application/json"
    req = Request(url, data=body, headers=request_headers)
    if "Authorization" in request_headers:
        # Never transfer a credential to a redirect destination.
        opener = build_opener(NoRedirect())
    else:
        opener = build_opener(PublicRedirects())
    with opener.open(req, timeout=timeout) as response:
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("response exceeds size limit")
        if not raw.strip():
            raise ValueError(f"empty response (HTTP {response.status})")
        return raw.decode(response.headers.get_content_charset() or "utf-8", "replace"), response.url


class Page(HTMLParser):
    def __init__(self, raw, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.links = []
        self.link_actions = []
        self.text = []
        self.scripts = []
        self._link = None
        self._script = None
        self._ignored = None
        self.feed(raw)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self._link = [urljoin(self.url, attrs["href"]), [], attrs.get("onclick")]
        if tag in {"script", "style", "noscript"}:
            self._ignored = tag
            if tag == "script":
                self._script = (attrs, [])
        if tag in {"p", "div", "h1", "h2", "h3", "li", "tr", "br", "section", "time"}:
            self.text.append("\n")
        if tag in {"th", "td"}:
            self.text.append(" ")
        if tag == "time" and attrs.get("datetime"):
            self.text.append(attrs["datetime"] + " ")
        if tag == "img" and attrs.get("alt"):
            self.text.append("\n" + attrs["alt"] + "\n")

    def handle_endtag(self, tag):
        if tag == "a" and self._link:
            url, parts, action = self._link
            label = " ".join(" ".join(parts).split())
            self.links.append((url, label))
            if action:
                self.link_actions.append((action, label))
            self._link = None
        if tag == self._ignored:
            if self._script:
                attrs, chunks = self._script
                if attrs.get("type") in {"application/json", "application/ld+json"}:
                    try:
                        self.scripts.append((attrs, json.loads("".join(chunks))))
                    except ValueError:
                        pass
            self._ignored = self._script = None

    def handle_data(self, data):
        if self._script:
            self._script[1].append(data)
        if self._ignored:
            return
        if self._link:
            self._link[1].append(data)
        self.text.append(data)

    @property
    def content(self):
        return re.sub(r"\n+", "\n", re.sub(r"[^\S\n]+", " ", "".join(self.text))).strip()
