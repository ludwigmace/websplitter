import hashlib
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import UTC, datetime
from html.parser import HTMLParser
from pathlib import Path

MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_ASSET_BYTES = 20 * 1024 * 1024
USER_AGENT = "Websplitter/0.1 (+public content capture)"
VOID_ELEMENTS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
REMOVE_ELEMENTS = {"script", "style", "noscript", "svg", "header", "footer", "form"}
CHROME_WORDS = re.compile(
    r"(?:^|[-_ ])(?:nav|navigation|header|footer|menu|cookie|banner)(?:$|[-_ ])",
    re.IGNORECASE,
)
DOCUMENT_EXTENSIONS = {".pdf", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".ppt", ".pptx", ".txt", ".rtf", ".csv"}


class CaptureError(Exception):
    """A clear, user-facing reason that a seed could not be captured."""


@dataclass
class Element:
    tag: str
    attrs: dict = field(default_factory=dict)
    children: list = field(default_factory=list)


class DocumentParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("document")
        self.stack = [self.root]
        self.metadata = {}

    def handle_starttag(self, tag, attrs):
        attributes = {key.lower(): value or "" for key, value in attrs}
        node = Element(tag.lower(), attributes)
        self.stack[-1].children.append(node)
        if tag.lower() not in VOID_ELEMENTS:
            self.stack.append(node)
        if tag.lower() == "meta":
            name = (attributes.get("name") or attributes.get("property") or "").lower()
            content = attributes.get("content", "").strip()
            keys = {
                "author": "author",
                "article:author": "author",
                "description": "description",
                "og:description": "description",
                "date": "published",
                "datepublished": "published",
                "article:published_time": "published",
                "publication_date": "published",
                "keywords": "tags",
                "news_keywords": "tags",
            }
            if name in keys and content:
                key = keys[name]
                if key == "tags":
                    self.metadata[key] = [part.strip() for part in content.split(",") if part.strip()]
                else:
                    self.metadata[key] = content

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID_ELEMENTS and len(self.stack) > 1:
            self.stack.pop()

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag.lower():
                del self.stack[index:]
                return

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def _walk(node):
    if isinstance(node, Element):
        yield node
        for child in node.children:
            yield from _walk(child)


def _text(node):
    if isinstance(node, str):
        return node
    return " ".join(_text(child) for child in node.children).strip()


def _is_chrome(node):
    if node.tag in REMOVE_ELEMENTS or node.attrs.get("hidden") is not None:
        return True
    labels = " ".join(
        node.attrs.get(attribute, "")
        for attribute in ("id", "class", "aria-label", "role")
    ).replace(".", " ")
    breadcrumb = bool(re.search(r"\bbreadcrumb\b", labels, re.IGNORECASE))
    if node.tag == "nav" and not breadcrumb:
        return True
    role = node.attrs.get("role", "").lower()
    if role in {"navigation", "banner", "contentinfo"} and not (
        role == "navigation" and breadcrumb
    ):
        return True
    chrome_labels = " ".join(
        node.attrs.get(attribute, "") for attribute in ("id", "class", "aria-label")
    ).replace(".", " ")
    return bool(CHROME_WORDS.search(chrome_labels))


def _inline(node):
    if isinstance(node, str):
        return re.sub(r"\s+", " ", node)
    if _is_chrome(node):
        return ""
    tag = node.tag
    if tag == "br":
        return "  \n"
    if tag == "img":
        alt = node.attrs.get("alt", "").strip()
        return f"[Image: {alt}]" if alt else ""
    content = "".join(_inline(child) for child in node.children)
    content = re.sub(r"[ \t]+\n", "\n", content)
    if tag == "a":
        href = node.attrs.get("href", "").strip()
        label = content.strip()
        return f"[{label}]({href})" if href and label else label
    if tag in {"strong", "b"} and content.strip():
        return f"**{content.strip()}**"
    if tag in {"em", "i"} and content.strip():
        return f"*{content.strip()}*"
    if tag == "code" and content.strip():
        return f"`{content.strip()}`"
    return content


def _markdown_table(node):
    row_nodes = [row for row in _walk(node) if row.tag == "tr"]
    table_rows = []
    for row_node in row_nodes:
        cells = [cell for cell in _walk(row_node) if cell.tag in {"th", "td"}]
        if cells:
            table_rows.append((row_node, [
                re.sub(r"\s+", " ", _inline(cell)).strip().replace("|", r"\|")
                for cell in cells
            ]))
    if not table_rows:
        return []
    width = max(len(row) for _, row in table_rows)
    rows = [row + [""] * (width - len(row)) for _, row in table_rows]
    header_index = next(
        (index for index, (row_node, _) in enumerate(table_rows) if any(cell.tag == "th" for cell in _walk(row_node))),
        0,
    )
    header = rows[header_index]
    body = rows[:header_index] + rows[header_index + 1 :]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return ["\n".join(lines)]


def _blocks(node, list_depth=0):
    if isinstance(node, str):
        return []
    if _is_chrome(node):
        return []
    tag = node.tag
    if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
        text = _inline(node).strip()
        return [f"{'#' * int(tag[1])} {text}"] if text else []
    if tag == "p":
        text = _inline(node).strip()
        return [text] if text else []
    if tag == "li":
        text = _inline(node).strip()
        prefix = "  " * list_depth + "- "
        nested = [line for child in node.children if isinstance(child, Element) and child.tag in {"ul", "ol"} for line in _blocks(child, list_depth + 1)]
        return ([prefix + text] if text else []) + nested
    if tag in {"ul", "ol"}:
        result = []
        for child in node.children:
            if isinstance(child, Element) and child.tag == "li":
                result.extend(_blocks(child, list_depth))
        return result
    if tag == "blockquote":
        text = " ".join(_inline(child).strip() for child in node.children).strip()
        return [f"> {text}"] if text else []
    if tag == "pre":
        text = "".join(_inline(child) if isinstance(child, Element) else child for child in node.children).strip()
        return [f"```\n{text}\n```"] if text else []
    if tag == "table":
        return _markdown_table(node)
    if tag in {"hr"}:
        return ["---"]

    result = []
    for child in node.children:
        if isinstance(child, Element) and child.tag in {"ul", "ol"}:
            result.extend(_blocks(child, list_depth))
        else:
            result.extend(_blocks(child, list_depth))
    if tag in {"div", "section", "article", "main"}:
        return result
    if tag in {"body", "document", "html"}:
        return result
    text = _inline(node).strip()
    return [text] if text else result


def _content_node(root):
    article = next((node for node in _walk(root) if node.tag == "article"), None)
    main = next((node for node in _walk(root) if node.tag == "main"), None)
    body = next((node for node in _walk(root) if node.tag == "body"), root)
    if main and article:
        return main
    return article or main or body


def _clean_markdown(root):
    content = _content_node(root)
    return "\n\n".join(line for line in _blocks(content) if line).strip() + "\n"


def _validate_url(url, allow_private):
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError as error:
        raise CaptureError("URL is malformed") from error
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise CaptureError("seed must be an absolute HTTP or HTTPS URL")
    try:
        port = parsed.port
    except ValueError as error:
        raise CaptureError("URL contains an invalid port") from error
    if parsed.username is not None or parsed.password is not None:
        raise CaptureError("URLs containing credentials are not supported")
    if not allow_private:
        try:
            port_number = port if port is not None else (443 if parsed.scheme == "https" else 80)
            addresses = {item[4][0] for item in socket.getaddrinfo(parsed.hostname, port_number)}
        except OSError as error:
            raise CaptureError(f"could not resolve host {parsed.hostname}: {error}") from error
        if any(not ipaddress.ip_address(address).is_global for address in addresses):
            raise CaptureError("private or local hosts are blocked; use --allow-private only for trusted local testing")
    return parsed


class SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, allow_private, boundary_url=None):
        super().__init__()
        self.allow_private = allow_private
        self.boundary_url = boundary_url

    def redirect_request(self, request, response, code, message, headers, new_url):
        _validate_url(new_url, self.allow_private)
        if self.boundary_url and not _within_boundary(new_url, self.boundary_url):
            raise CaptureError("redirect leaves the configured site boundary")
        return super().redirect_request(request, response, code, message, headers, new_url)


def _within_boundary(url, boundary_url):
    try:
        parsed = urllib.parse.urlsplit(url)
        boundary = urllib.parse.urlsplit(boundary_url)
        parsed_port = parsed.port
        boundary_port = boundary.port
    except ValueError:
        return False
    if (
        parsed.username is not None
        or parsed.password is not None
        or boundary.username is not None
        or boundary.password is not None
    ):
        return False
    parsed_scheme = parsed.scheme.lower()
    boundary_scheme = boundary.scheme.lower()
    parsed_origin = (
        parsed_scheme,
        (parsed.hostname or "").lower(),
        parsed_port if parsed_port is not None else (443 if parsed_scheme == "https" else 80),
    )
    boundary_origin = (
        boundary_scheme,
        (boundary.hostname or "").lower(),
        boundary_port if boundary_port is not None else (443 if boundary_scheme == "https" else 80),
    )
    if parsed_origin != boundary_origin:
        return False
    boundary_path = boundary.path.rstrip("/") or "/"
    return parsed.path == boundary_path or parsed.path.startswith(
        boundary_path.rstrip("/") + "/"
    )


def _fetch(
    url,
    allow_private,
    max_bytes=MAX_PAGE_BYTES,
    tolerate_http_errors=False,
    timeout=15,
    boundary_url=None,
):
    _validate_url(url, allow_private)
    if boundary_url and not _within_boundary(url, boundary_url):
        raise CaptureError("URL is outside the configured site boundary")
    opener = urllib.request.build_opener(SafeRedirectHandler(allow_private, boundary_url))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.1"})
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as error:
        if tolerate_http_errors:
            body = error.read(max_bytes + 1)
            return error.code, error.headers.get_content_type(), body
        if error.code in {401, 403}:
            raise CaptureError(f"seed is inaccessible (HTTP {error.code}); authenticated or private content is not fetched") from error
        raise CaptureError(f"seed request failed with HTTP {error.code}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise CaptureError(f"could not fetch seed: {error}") from error
    with response:
        status = response.status
        content_type = response.headers.get_content_type()
        body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise CaptureError(f"seed exceeds the {max_bytes}-byte page limit")
    return status, content_type, body


def _render_page(url, allow_private, boundary_url, robots, timeout):
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise CaptureError(
            "JavaScript rendering requires the optional browser dependencies; "
            "install websplitter[render] and run playwright install chromium"
        ) from error

    blocked_navigation = []
    request_count = 0
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                timeout=max(1, int(timeout * 1000)),
            )
            try:
                context = browser.new_context(
                    service_workers="block",
                    user_agent="Websplitter/0.1 (+public content capture)",
                )
                page = context.new_page()

                def check_request(route):
                    nonlocal request_count
                    request = route.request
                    request_count += 1
                    reason = None
                    parsed = urllib.parse.urlsplit(request.url)
                    if request_count > 100:
                        reason = "browser request limit reached"
                    elif parsed.scheme in {"data", "blob", "about"}:
                        route.continue_()
                        return
                    elif request.resource_type in {"image", "media", "font"}:
                        route.abort()
                        return
                    elif parsed.scheme not in {"http", "https"}:
                        reason = "browser request uses an unsupported URL scheme"
                    elif not _within_boundary(request.url, boundary_url):
                        reason = "browser request is outside the configured site boundary"
                    elif not robots.can_fetch("Websplitter", request.url):
                        reason = "browser request is disallowed by robots.txt"
                    else:
                        try:
                            _validate_url(request.url, allow_private)
                        except CaptureError as error:
                            reason = str(error)

                    if reason:
                        if request.is_navigation_request():
                            blocked_navigation.append(reason)
                        route.abort("blockedbyclient")
                    else:
                        route.continue_()

                page.route("**/*", check_request)
                response = page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=max(1, int(timeout * 1000)),
                )
                if blocked_navigation:
                    raise CaptureError(blocked_navigation[0])
                if response and response.status in {401, 403}:
                    raise CaptureError(
                        f"inaccessible (HTTP {response.status}); authenticated content is not fetched"
                    )
                if response and not 200 <= response.status < 300:
                    raise CaptureError(f"browser rendering returned HTTP {response.status}")
                if response is None:
                    raise CaptureError("browser rendering returned no page response")
                try:
                    page.wait_for_load_state(
                        "networkidle",
                        timeout=max(1, min(5000, int(timeout * 1000))),
                    )
                except PlaywrightTimeoutError:
                    pass
                if blocked_navigation:
                    raise CaptureError(blocked_navigation[0])
                source_body = response.body()
                if len(source_body) > MAX_PAGE_BYTES:
                    raise CaptureError(
                        f"rendered page exceeds the {MAX_PAGE_BYTES}-byte page limit"
                    )
                return page.content(), response.status, source_body
            finally:
                browser.close()
    except CaptureError:
        raise
    except (PlaywrightError, OSError) as error:
        raise CaptureError(f"browser rendering failed: {error}") from error


def _check_robots(seed_url, allow_private, check_seed=True, timeout=15):
    parsed = urllib.parse.urlsplit(seed_url)
    robots_url = urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "/robots.txt", "", ""))
    try:
        status, _, body = _fetch(
            robots_url,
            allow_private,
            max_bytes=512 * 1024,
            tolerate_http_errors=True,
            timeout=timeout,
        )
    except CaptureError as error:
        raise CaptureError(f"could not check robots.txt; refusing capture: {error}") from error
    rules = urllib.robotparser.RobotFileParser(robots_url)
    if status == 404:
        rules.parse([])
        return rules
    if status in {401, 403}:
        raise CaptureError(f"robots.txt is inaccessible (HTTP {status}); refusing capture")
    if not 200 <= status < 300:
        raise CaptureError(f"robots.txt returned HTTP {status}; refusing capture")
    rules.parse(body.decode("utf-8", errors="replace").splitlines())
    if check_seed and not rules.can_fetch("Websplitter", seed_url):
        raise CaptureError("seed is disallowed by robots.txt")
    return rules


def _metadata(parsed, parser):
    result = dict(parser.metadata)
    for node in _walk(parser.root):
        if node.tag == "title":
            title = _text(node).strip()
            if title:
                result.setdefault("title", title)
        if node.tag == "link" and node.attrs.get("rel", "").lower() == "canonical":
            href = node.attrs.get("href", "").strip()
            if href:
                result["canonical_url"] = urllib.parse.urljoin(parsed.geturl(), href)
    return result


def _asset_candidates(root, seed_url, boundary_url, include_outside=False):
    boundary = urllib.parse.urlsplit(boundary_url)
    base_origin = (boundary.scheme.lower(), boundary.netloc.lower())

    def visit(node, ancestors=()):
        if not isinstance(node, Element):
            return
        if node.tag in {"img", "source"} and node.attrs.get("src"):
            try:
                url = urllib.parse.urljoin(seed_url, node.attrs["src"])
            except ValueError:
                url = ""
            yield {
                "url": url,
                "relationship": "image" if node.tag == "img" else "media-source",
                "alt": node.attrs.get("alt", "").strip() or None,
                "caption": next(
                    (_text(figure_child).strip() for ancestor in reversed(ancestors)
                     if ancestor.tag == "figure"
                     for figure_child in ancestor.children
                     if isinstance(figure_child, Element) and figure_child.tag == "figcaption"),
                    None,
                ),
            }
        if node.tag == "a" and node.attrs.get("href"):
            try:
                url = urllib.parse.urljoin(seed_url, node.attrs["href"])
            except ValueError:
                url = ""
            path = urllib.parse.urlsplit(url).path
            if Path(path).suffix.lower() in DOCUMENT_EXTENSIONS:
                yield {
                    "url": url,
                    "relationship": "linked-document",
                    "alt": None,
                    "caption": _inline(node).strip() or None,
                }
        next_ancestors = ancestors + (node,)
        for child in node.children:
            yield from visit(child, next_ancestors)

    for candidate in visit(root):
        parsed_url = urllib.parse.urlsplit(candidate["url"])
        if not include_outside and (
            (parsed_url.scheme.lower(), parsed_url.netloc.lower()) != base_origin
            or not _within_boundary(candidate["url"], boundary_url)
        ):
            continue
        if parsed_url.username is not None or parsed_url.password is not None:
            continue
        yield candidate


def _save_assets(root, seed_url, boundary_url, output, allow_private, robots):
    asset_dir = output / "assets"
    records = []
    used_names = set()
    for candidate in _asset_candidates(root, seed_url, boundary_url):
        if not robots.can_fetch("Websplitter", candidate["url"]):
            continue
        try:
            status, media_type, body = _fetch(candidate["url"], allow_private, MAX_ASSET_BYTES)
        except CaptureError:
            continue
        if not 200 <= status < 300:
            continue
        path_part = urllib.parse.urlsplit(candidate["url"]).path
        filename = Path(path_part).name or "asset"
        filename = re.sub(r"[^A-Za-z0-9._-]", "_", filename)
        if filename in used_names:
            digest = hashlib.sha256(candidate["url"].encode("utf-8")).hexdigest()[:10]
            filename = f"{Path(filename).stem}-{digest}{Path(filename).suffix}"
        used_names.add(filename)
        asset_dir.mkdir(parents=True, exist_ok=True)
        relative_path = Path("assets") / filename
        (output / relative_path).write_bytes(body)
        records.append({
            "source_page_url": seed_url,
            "url": candidate["url"],
            "filename": filename,
            "media_type": media_type,
            "path": relative_path.as_posix(),
            "content_hash": hashlib.sha256(body).hexdigest(),
            "byte_size": len(body),
            "relationship": candidate["relationship"],
            "alt": candidate["alt"],
            "caption": candidate["caption"],
        })
    return records


def capture_page(seed_url, output, boundary=None, allow_private=False):
    parsed = _validate_url(seed_url, allow_private)
    boundary_url = boundary or f"{parsed.scheme}://{parsed.netloc}/"
    boundary_parsed = _validate_url(boundary_url, allow_private)
    if boundary_parsed.scheme != parsed.scheme or boundary_parsed.netloc.lower() != parsed.netloc.lower():
        raise CaptureError("the Asset boundary must use the seed page's origin")
    robots = _check_robots(seed_url, allow_private)
    status, content_type, body = _fetch(seed_url, allow_private)
    if status < 200 or status >= 300:
        raise CaptureError(f"seed request returned unsupported HTTP status {status}")
    if content_type not in {"text/html", "application/xhtml+xml"}:
        raise CaptureError(f"unsupported seed content type: {content_type}")

    parser = DocumentParser()
    try:
        parser.feed(body.decode("utf-8", errors="replace"))
    except Exception as error:
        raise CaptureError(f"could not parse seed HTML: {error}") from error
    markdown = _clean_markdown(parser.root)
    if not markdown.strip():
        raise CaptureError("seed contains no supported readable page content")

    output = Path(output)
    pages = output / "pages"
    pages.mkdir(parents=True, exist_ok=True)
    fetched_at = datetime.now(UTC).isoformat()
    snapshot = {
        "source_url": seed_url,
        "fetched_at": fetched_at,
        "response_status": status,
        "content_hash": hashlib.sha256(body).hexdigest(),
    }
    (output / "snapshot.json").write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (pages / "index.md").write_text(markdown, encoding="utf-8")
    (pages / "metadata.json").write_text(json.dumps(_metadata(parsed, parser), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    assets = _save_assets(_content_node(parser.root), seed_url, boundary_url, output, allow_private, robots)
    (output / "assets.json").write_text(json.dumps(assets, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return output
