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


def comparison_source(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    repo = r"/(?:brave-people|chanyeong-dev)/dev-event(?:/|\.git$|$)"
    return host == "devevent.app" or host.endswith(".devevent.app") or (
        host in {"github.com", "raw.githubusercontent.com", "codeload.github.com", "api.github.com"}
        and re.match(repo, parsed.path.lower().removeprefix("/repos")) is not None
    )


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
    query = ""
    if host in {"m.kwater.or.kr", "www.kwater.or.kr"} and path == "/kiwe/news/notiView.do":
        params = parse_qs(parsed.query)
        query = urlencode({key: params[key][0] for key in ("brdId", "s_mid", "seq") if key in params})
        host = "m.kwater.or.kr"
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
    if comparison_source(url):
        raise ValueError("comparison source is excluded from collection")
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


def request(url, *, payload=None, headers=None, timeout=12, binary=False):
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
        if binary:
            return raw, response.url
        return raw.decode(response.headers.get_content_charset() or "utf-8", "replace"), response.url


class Page(HTMLParser):
    def __init__(self, raw, url):
        super().__init__(convert_charrefs=True)
        self.url = url
        self.links = []
        self.link_actions = []
        self.text = []
        self.scripts = []
        self.metadata = {}
        self.images = []
        self._link = None
        self._script = None
        self._ignored = None
        self.feed(raw)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "meta" and (key := attrs.get("property") or attrs.get("name")) and attrs.get("content"):
            self.metadata.setdefault(key.lower(), []).append(attrs["content"])
        if tag == "img" and (src := attrs.get("data-src") or attrs.get("src")):
            self.images.append((urljoin(self.url, src), attrs.get("alt", "")))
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
