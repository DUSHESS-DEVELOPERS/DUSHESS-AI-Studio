import json
import re
import socket
import time
from collections import deque
from dataclasses import dataclass
from html.parser import HTMLParser
from ipaddress import ip_address
from urllib.parse import quote, urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import urllib3

from backend.training.dataset import Corpus, prepare

AGENT = "DushessAI"
MAX_BYTES = 2 * 1024 * 1024
MAX_PAGES = 20


@dataclass(frozen=True)
class Page:
    url: str
    title: str
    text: str


class Article(HTMLParser):
    hidden = {
        "script",
        "style",
        "nav",
        "aside",
        "footer",
        "header",
        "form",
        "noscript",
        "svg",
        "template",
    }
    blocks = {
        "p",
        "article",
        "main",
        "section",
        "div",
        "ul",
        "li",
        "pre",
        "h1",
        "h2",
        "h3",
        "br",
    }

    def __init__(self) -> None:
        super().__init__()
        self.depth = 0
        self.in_title = False
        self.title = ""
        self.body: list[str] = []
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.hidden:
            self.depth += 1
        if self.depth:
            return
        if tag == "title":
            self.in_title = True
        if tag in self.blocks:
            self.body.append("\n")
        if tag == "a" and len(self.links) < 200:
            href = dict(attrs).get("href")
            if href and not href.startswith(("#", "?", "mailto:", "javascript:")):
                self.links.append(href)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.hidden:
            self.depth = max(0, self.depth - 1)
        if tag == "title":
            self.in_title = False
        if not self.depth and tag in self.blocks:
            self.body.append("\n")

    def handle_data(self, data: str) -> None:
        if self.depth:
            return
        if self.in_title:
            self.title += data
        else:
            self.body.append(data)

    def extract(self) -> str:
        paragraphs = (
            " ".join(line.split()) for line in "".join(self.body).splitlines()
        )
        return "\n".join(dict.fromkeys(p for p in paragraphs if len(p) >= 24))


def public_url(url: str) -> str:
    if len(url) > 2048 or "\\" in url or any(ord(c) < 32 for c in url):
        raise ValueError("Invalid URL")
    parsed = urlsplit(url.strip())
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
    ):
        raise ValueError("Use a public HTTPS link without credentials")
    host = parsed.hostname.encode("idna").decode("ascii").lower()
    if not re.fullmatch(r"[a-z0-9.-]+", host) or "." not in host:
        raise ValueError("Invalid public host")
    return (
        f"https://{host}"
        + quote(parsed.path or "/", safe="/%:+,;=@-._~")
        + ("?" + quote(parsed.query, safe="=&+%/,?:@") if parsed.query else "")
    )


def fetch(url: str) -> tuple[int, str, str, str]:
    parts = urlsplit(public_url(url))
    host = parts.netloc
    addresses = [
        ip_address(str(info[4][0]))
        for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ]
    if not addresses or any(
        not addr.is_global or addr.is_multicast for addr in addresses
    ):
        raise ValueError("Public addresses only")
    address = min(addresses, key=lambda a: a.version)
    path = parts.path + ("?" + parts.query if parts.query else "")
    with urllib3.HTTPSConnectionPool(
        str(address),
        port=443,
        server_hostname=host,
        assert_hostname=host,
        cert_reqs="CERT_REQUIRED",
    ) as pool:
        response = pool.request(
            "GET",
            path,
            headers={
                "Host": host,
                "User-Agent": "DushessAI/1.0 (local dataset reader)",
                "Accept-Encoding": "identity",
            },
            timeout=urllib3.Timeout(connect=4, read=7),
            redirect=False,
            retries=False,
            preload_content=False,
        )
        try:
            mime = response.headers.get("Content-Type", "").lower()
            location = response.headers.get("Location", "")
            if response.status != 200:
                return response.status, mime, location, ""
            if (
                response.headers.get("Content-Encoding", "identity").lower()
                != "identity"
            ):
                raise ValueError("Unsupported response encoding")
            raw = response.read(MAX_BYTES + 1, decode_content=False)
            if len(raw) > MAX_BYTES:
                raise ValueError("Page exceeds 2 MiB")
            charset = re.search(r"charset=[\"']?([\w-]+)", mime)
            encoding = charset[1] if charset else "utf-8-sig"
            if encoding not in (
                "utf-8",
                "utf8",
                "utf-8-sig",
                "windows-1251",
                "cp1251",
                "iso-8859-1",
                "us-ascii",
            ):
                raise ValueError("Unsupported text encoding")
            return (
                response.status,
                mime.split(";")[0].strip(),
                location,
                raw.decode(encoding),
            )
        finally:
            response.close()


def read_pages(
    seeds: list[str], limit: int, follow: bool
) -> tuple[list[Page], list[str]]:
    if not 1 <= len(seeds) <= limit <= MAX_PAGES:
        raise ValueError("Choose between 1 and 20 pages")
    queue = deque((public_url(url), 0, 0) for url in seeds)
    rules: dict[str, RobotFileParser] = {}
    last: dict[str, float] = {}
    seen: set[str] = set()
    pages: list[Page] = []
    errors: list[str] = []
    while queue and len(pages) < limit and len(seen) < limit * 3:
        url, depth, redirects = queue.popleft()
        if url in seen:
            continue
        seen.add(url)
        host = urlsplit(url).netloc
        try:
            if host not in rules:
                status, _, _, robots = fetch(f"https://{host}/robots.txt")
                if status not in (200, 404, 410):
                    raise ValueError(f"robots.txt HTTP {status}")
                policy = RobotFileParser()
                policy.parse(robots.splitlines())
                rules[host] = policy
                last[host] = time.monotonic()
            policy = rules[host]
            if not policy.can_fetch(AGENT, url):
                raise ValueError("robots.txt disallows this page")
            delay = max(1, int(policy.crawl_delay(AGENT) or 0))
            if delay > 10:
                raise ValueError("Long crawl delay, skipped")
            time.sleep(max(0, last[host] + delay - time.monotonic()))
            last[host] = time.monotonic()
            status, mime, location, body = fetch(url)
            if status in (301, 302, 303, 307, 308) and location and redirects < 3:
                queue.appendleft(
                    (public_url(urljoin(url, location)), depth, redirects + 1)
                )
                continue
            if status != 200:
                raise ValueError(f"HTTP {status}")
            parser = Article()
            if mime in ("text/html", "application/xhtml+xml"):
                parser.feed(body)
                parser.close()
                text = parser.extract()
            elif mime in ("text/plain", "text/markdown"):
                text = body.strip()
            else:
                raise ValueError(f"Unsupported content: {mime}")
            if follow and depth == 0:
                for link in parser.links:
                    try:
                        other = public_url(urljoin(url, link))
                    except ValueError:
                        continue
                    if urlsplit(other).netloc == host and not urlsplit(other).query:
                        queue.append((other, 1, 0))
            if len(text) < 40:
                raise ValueError("Too little readable text")
            if not any(p.text == text for p in pages):
                pages.append(
                    Page(url, " ".join(parser.title.split())[:150] or host, text)
                )
        except (ValueError, OSError, urllib3.exceptions.HTTPError) as exc:
            errors.append(f"{host} — {exc}")
    return pages, errors


def web_corpus(pages: list[Page]) -> Corpus:
    data = "\n".join(
        json.dumps({"text": page.text}, ensure_ascii=False) for page in pages
    )
    return prepare(data.encode(), True)
