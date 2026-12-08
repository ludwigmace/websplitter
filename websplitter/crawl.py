import hashlib
import json
import posixpath
import re
import shutil
import time
import urllib.error
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from collections import deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .capture import (
    DOCUMENT_EXTENSIONS,
    MAX_ASSET_BYTES,
    MAX_PAGE_BYTES,
    CaptureError,
    DocumentParser,
    Element,
    _asset_candidates,
    _check_robots,
    _clean_markdown,
    _content_node,
    _fetch,
    _metadata,
    _render_page,
    _validate_url,
    _walk,
    _within_boundary,
)

TRACKING_PARAMETERS = {
    "_ga",
    "_gl",
    "dclid",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "msclkid",
    "yclid",
}


def _normalize_url(url):
    try:
        parsed = urllib.parse.urlsplit(url)
    except ValueError:
        return url
    scheme = parsed.scheme.lower()
    hostname = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        port = None
    host = f"[{hostname}]" if ":" in hostname else hostname
    netloc = host
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        netloc = f"{host}:{port}"
    path = posixpath.normpath(re.sub(r"/{2,}", "/", parsed.path or "/"))
    if not path.startswith("/"):
        path = "/" + path
    if path != "/":
        path = re.sub(r"/{2,}", "/", path)
        path = path.rstrip("/")
    query_parameters = [
        (name, value)
        for name, value in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if not name.lower().startswith("utm_") and name.lower() not in TRACKING_PARAMETERS
    ]
    query = urllib.parse.urlencode(sorted(query_parameters))
    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def _page_path(url):
    parsed = urllib.parse.urlsplit(url)
    segments = [segment for segment in urllib.parse.unquote(parsed.path).split("/") if segment]
    safe_segments = [re.sub(r"[^A-Za-z0-9._-]", "_", segment) for segment in segments]
    safe_segments = [segment if segment not in {".", ".."} else "_" for segment in safe_segments]
    if not safe_segments:
        safe_segments = ["index.md"]
    else:
        safe_segments[-1] = f"{Path(safe_segments[-1]).stem}.md"
    if parsed.query:
        digest = hashlib.sha256(parsed.query.encode("utf-8")).hexdigest()[:10]
        stem = Path(safe_segments[-1])
        safe_segments[-1] = f"{stem.stem}-{digest}{stem.suffix}"
    return Path("pages", *safe_segments)


def _extraction_flags(markdown: str, source_bytes: bytes) -> list[str]:
    flags = []
    visible_markdown = re.sub(r"\]\([^)]+\)", "]", markdown)
    word_count = len(re.findall(r"\b[\w'-]+\b", visible_markdown))
    if len(source_bytes) > 1000 and word_count < 12:
        flags.append(
            f"Clean Page contains very little readable text ({word_count} words) "
            "despite a substantial HTML response; inspect for omitted content."
        )

    links = re.findall(r"\[([^\]]+)\]\([^)]+\)", markdown)
    if len(links) >= 12:
        link_words = sum(len(re.findall(r"\b[\w'-]+\b", label)) for label in links)
        if word_count and link_words / word_count >= 0.65:
            flags.append(
                f"Clean Page is dominated by links ({len(links)} links; "
                "at least 65% of its words are link labels); inspect for interface clutter."
            )
    return flags


def _parse_links(parser, current_url):
    content = _content_node(parser.root)
    for node in _walk(content):
        if isinstance(node, Element) and node.tag == "a" and node.attrs.get("href"):
            href = node.attrs["href"].strip()
            try:
                absolute = urllib.parse.urljoin(current_url, href)
                parsed = urllib.parse.urlsplit(absolute)
            except ValueError:
                continue
            path = parsed.path
            if (
                parsed.scheme in {"http", "https"}
                and Path(path).suffix.lower() not in DOCUMENT_EXTENSIONS
            ):
                yield absolute


def _needs_render(parser: DocumentParser, markdown: str) -> bool:
    if not markdown.strip():
        return True
    words = len(re.findall(r"\b[\w'-]+\b", markdown))
    if words > 80:
        return False
    text = " ".join(markdown.split()).casefold()
    app_shell = any(
        re.search(r"(?:^|[-_])(?:app|root|__next|content)(?:$|[-_])", value.casefold())
        for node in _walk(parser.root)
        for value in (node.attrs.get("id", ""), node.attrs.get("class", ""))
    )
    placeholder = re.search(
        r"\b(?:please wait|initializing|enable javascript|javascript is required)\b",
        text,
    ) or re.search(r"\bloading(?:\s*(?:\.{2,}|…))", text)
    if placeholder and (app_shell or re.search(r"\b(?:please wait|enable javascript)\b", text)):
        return True
    return app_shell and words <= 30


def _robots_delay(robots):
    delay = robots.crawl_delay("Websplitter") or 0
    rate = robots.request_rate("Websplitter")
    if rate and rate.requests:
        delay = max(delay, rate.seconds / rate.requests)
    return delay


def _wait_for_robots_delay(delay, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= delay:
        return False
    if delay:
        time.sleep(delay)
    return True


def _prepare_snapshot_output(output: Path) -> str:
    """Keep the previous point-in-time run before reusing its working directory."""
    snapshot_id = uuid.uuid4().hex
    history = output / "history"
    previous_manifest = output / "snapshot.json"
    if previous_manifest.is_file():
        try:
            previous_id = json.loads(previous_manifest.read_text(encoding="utf-8")).get(
                "snapshot_id"
            )
        except (json.JSONDecodeError, OSError, AttributeError):
            previous_id = None
        if not isinstance(previous_id, str) or not previous_id:
            previous_id = uuid.uuid4().hex
        history.mkdir(parents=True, exist_ok=True)
        archive = history / previous_id
        suffix = 2
        while archive.exists():
            archive = history / f"{previous_id}-{suffix}"
            suffix += 1
        shutil.copytree(output, archive, ignore=shutil.ignore_patterns("history"))
        for child in output.iterdir():
            if child.name == "history":
                continue
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    output.mkdir(parents=True, exist_ok=True)
    return snapshot_id


def _sitemap_urls(robots, boundary_url, allow_private, deadline, report, delay):
    urls = []
    pending = deque((sitemap_url, 0) for sitemap_url in robots.site_maps() or [])
    visited = set()
    while pending:
        sitemap_url, depth = pending.popleft()
        if sitemap_url in visited:
            continue
        visited.add(sitemap_url)
        entry = {"url": sitemap_url}
        if not _within_boundary(sitemap_url, boundary_url):
            entry.update(status="skipped", reason="outside configured site boundary")
            report.append(entry)
            continue
        if not robots.can_fetch("Websplitter", sitemap_url):
            entry.update(status="skipped", reason="disallowed by robots.txt")
            report.append(entry)
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not _wait_for_robots_delay(delay, deadline):
            entry.update(status="skipped", reason="crawl time limit reached")
            report.append(entry)
            continue
        remaining = deadline - time.monotonic()
        try:
            status, _, body = _fetch(
                sitemap_url,
                allow_private,
                max_bytes=MAX_PAGE_BYTES,
                tolerate_http_errors=True,
                timeout=min(15, remaining),
                boundary_url=boundary_url,
            )
            if not 200 <= status < 300:
                raise CaptureError(f"HTTP {status}")
            root = ET.fromstring(body)
            root_kind = root.tag.rsplit("}", 1)[-1]
            locs = [
                urllib.parse.urljoin(sitemap_url, node.text.strip())
                for node in root.iter()
                if node.tag.rsplit("}", 1)[-1] == "loc" and node.text
            ]
            if root_kind == "sitemapindex" and depth < 5:
                pending.extend((loc, depth + 1) for loc in locs)
                entry.update(status="read", sitemaps_discovered=len(locs))
            elif root_kind == "urlset":
                urls.extend(locs)
                entry.update(status="read", discovered=len(locs))
            else:
                raise CaptureError(f"unsupported sitemap root element: {root_kind}")
        except (CaptureError, ET.ParseError, urllib.error.URLError, OSError) as error:
            entry.update(status="failed", reason=str(error))
        report.append(entry)
    return urls


def crawl_site(
    seed_url,
    output,
    boundary=None,
    allow_private=False,
    max_pages=20,
    max_depth=2,
    max_seconds=60,
    max_asset_bytes=MAX_ASSET_BYTES,
):
    if max_pages < 1:
        raise CaptureError("max_pages must be at least 1")
    if max_depth < 0:
        raise CaptureError("max_depth cannot be negative")
    if max_seconds <= 0:
        raise CaptureError("max_seconds must be greater than 0")
    if max_asset_bytes < 1:
        raise CaptureError("max_asset_bytes must be at least 1")

    seed_urls = [seed_url] if isinstance(seed_url, str) else list(seed_url)
    if not seed_urls:
        raise CaptureError("at least one seed URL is required")
    seed_url = seed_urls[0]
    parsed = _validate_url(seed_url, allow_private)
    for candidate in seed_urls[1:]:
        _validate_url(candidate, allow_private)
    boundary_url = boundary or f"{parsed.scheme}://{parsed.netloc}/"
    _validate_url(boundary_url, allow_private)
    if any(not _within_boundary(candidate, boundary_url) for candidate in seed_urls):
        raise CaptureError("the page boundary must include every seed and use its origin")
    deadline = time.monotonic() + max_seconds
    robots = _check_robots(
        seed_url,
        allow_private,
        check_seed=False,
        timeout=min(15, max_seconds),
    )
    delay = _robots_delay(robots)
    output = Path(output)
    snapshot_id = _prepare_snapshot_output(output)
    pages_root = output / "pages"
    pages_root.mkdir(parents=True, exist_ok=True)
    report: dict[str, list[dict[str, Any]]] = {"pages": [], "assets": [], "sitemaps": []}
    queue: deque[tuple[str, int, str]] = deque()
    queued = set()
    for candidate in seed_urls:
        key = _normalize_url(candidate)
        if key not in queued:
            queue.append((candidate, 0, "seed"))
            queued.add(key)
    attempted_pages: set[str] = set()
    captured_keys: set[str] = set()
    canonical_keys: dict[str, str] = {}
    page_path_owners: dict[str, str] = {}
    asset_names: set[str] = set()
    asset_urls: set[str] = set()
    asset_records = []

    for sitemap_url in _sitemap_urls(
        robots, boundary_url, allow_private, deadline, report["sitemaps"], delay
    ):
        key = _normalize_url(sitemap_url)
        if key not in queued:
            queue.append((sitemap_url, 1, "sitemap"))
            queued.add(key)

    while queue:
        url, depth, discovered_by = queue.popleft()
        key = _normalize_url(url)
        item = {"url": url, "depth": depth, "discovered_by": discovered_by}
        if not _within_boundary(url, boundary_url):
            item.update(status="skipped", reason="outside configured site boundary")
            report["pages"].append(item)
            continue
        if depth > max_depth:
            item.update(status="skipped", reason="link-depth limit reached")
            report["pages"].append(item)
            continue
        if not robots.can_fetch("Websplitter", url):
            item.update(status="skipped", reason="disallowed by robots.txt")
            report["pages"].append(item)
            continue
        if key in captured_keys:
            item.update(status="skipped", reason="duplicate normalized URL")
            report["pages"].append(item)
            continue
        if key in canonical_keys:
            item.update(status="skipped", reason=f"duplicate canonical URL: {canonical_keys[key]}")
            report["pages"].append(item)
            continue
        if len(attempted_pages) >= max_pages:
            item.update(status="skipped", reason="page-count limit reached")
            report["pages"].append(item)
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not _wait_for_robots_delay(delay, deadline):
            item.update(
                status="skipped", reason="crawl time limit reached while respecting robots.txt"
            )
            report["pages"].append(item)
            continue
        remaining = deadline - time.monotonic()
        attempted_pages.add(key)
        try:
            status, content_type, body = _fetch(
                url,
                allow_private,
                max_bytes=MAX_PAGE_BYTES,
                tolerate_http_errors=True,
                timeout=min(15, remaining),
                boundary_url=boundary_url,
            )
            if status in {401, 403}:
                raise CaptureError(
                    f"inaccessible (HTTP {status}); authenticated content is not fetched"
                )
            if not 200 <= status < 300:
                raise CaptureError(f"HTTP {status}")
            if content_type not in {"text/html", "application/xhtml+xml"}:
                page_kind = "seed" if url == seed_url else "page"
                raise CaptureError(f"unsupported {page_kind} content type: {content_type}")
            parser = DocumentParser()
            parser.feed(body.decode("utf-8", errors="replace"))
            markdown = _clean_markdown(parser.root)
            if _needs_render(parser, markdown):
                render_remaining = deadline - time.monotonic()
                if render_remaining <= 0:
                    raise CaptureError("crawl time limit reached before JavaScript rendering")
                rendered_html, status, body = _render_page(
                    url,
                    allow_private,
                    boundary_url,
                    robots,
                    render_remaining,
                )
                parser = DocumentParser()
                parser.feed(rendered_html)
                markdown = _clean_markdown(parser.root)
                if not markdown.strip():
                    raise CaptureError(
                        "page contains no supported readable content after JavaScript rendering"
                    )
        except (CaptureError, urllib.error.URLError, OSError, TimeoutError) as error:
            item.update(status="failed", reason=str(error))
            report["pages"].append(item)
            continue

        final_url = _normalize_url(url)
        metadata = _metadata(urllib.parse.urlsplit(url), parser)
        canonical = metadata.get("canonical_url")
        canonical_key = (
            _normalize_url(canonical)
            if canonical and _within_boundary(canonical, boundary_url)
            else final_url
        )
        canonical_keys[canonical_key] = url
        canonical_keys[final_url] = url
        captured_keys.add(final_url)
        fetched_at = datetime.now(UTC).isoformat()
        provenance = {
            "source_url": url,
            "fetched_at": fetched_at,
            "response_status": status,
            "content_hash": hashlib.sha256(body).hexdigest(),
        }
        metadata.update(provenance)
        relative_page = _page_path(url)
        path_key = relative_page.as_posix()
        if path_key in page_path_owners and page_path_owners[path_key] != url:
            digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:10]
            relative_page = relative_page.with_name(
                f"{relative_page.stem}-{digest}{relative_page.suffix}"
            )
        page_path_owners[relative_page.as_posix()] = url
        page_file = output / relative_page
        page_file.parent.mkdir(parents=True, exist_ok=True)
        page_file.write_text(markdown, encoding="utf-8")
        metadata_file = page_file.with_name(f"{page_file.stem}.metadata.json")
        metadata_file.write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        item.update(
            status="captured",
            canonical_url=canonical or url,
            path=relative_page.as_posix(),
            content_hash=provenance["content_hash"],
            response_status=status,
            fetched_at=fetched_at,
            extraction_flags=_extraction_flags(markdown, body),
        )
        report["pages"].append(item)

        for candidate in _asset_candidates(
            _content_node(parser.root), url, boundary_url, include_outside=True
        ):
            asset_url = candidate["url"]
            asset_key = (
                _normalize_url(asset_url)
                if urllib.parse.urlsplit(asset_url).scheme in {"http", "https"}
                else asset_url
            )
            asset_item = {
                "source_page_url": url,
                "url": asset_url,
                "relationship": candidate["relationship"],
            }
            if asset_key in asset_urls:
                asset_item.update(status="skipped", reason="duplicate Asset URL")
                report["assets"].append(asset_item)
                continue
            asset_urls.add(asset_key)
            if not _within_boundary(asset_url, boundary_url):
                asset_item.update(status="skipped", reason="outside configured site boundary")
                report["assets"].append(asset_item)
                continue
            if not robots.can_fetch("Websplitter", asset_url):
                asset_item.update(status="skipped", reason="disallowed by robots.txt")
                report["assets"].append(asset_item)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not _wait_for_robots_delay(delay, deadline):
                asset_item.update(
                    status="skipped",
                    reason="crawl time limit reached while respecting robots.txt",
                )
                report["assets"].append(asset_item)
                continue
            remaining = deadline - time.monotonic()
            try:
                asset_status, media_type, asset_body = _fetch(
                    asset_url,
                    allow_private,
                    max_bytes=max_asset_bytes,
                    tolerate_http_errors=True,
                    timeout=min(15, remaining),
                    boundary_url=boundary_url,
                )
                if not 200 <= asset_status < 300:
                    raise CaptureError(f"HTTP {asset_status}")
            except (CaptureError, urllib.error.URLError, OSError, TimeoutError) as error:
                asset_item.update(status="failed", reason=str(error))
                report["assets"].append(asset_item)
                continue

            filename = re.sub(
                r"[^A-Za-z0-9._-]", "_", Path(urllib.parse.urlsplit(asset_url).path).name or "asset"
            )
            if filename in asset_names:
                digest = hashlib.sha256(asset_url.encode("utf-8")).hexdigest()[:10]
                filename = f"{Path(filename).stem}-{digest}{Path(filename).suffix}"
            asset_names.add(filename)
            relative_asset = Path("assets") / filename
            (output / "assets").mkdir(parents=True, exist_ok=True)
            (output / relative_asset).write_bytes(asset_body)
            asset_record = {
                "source_page_url": url,
                "url": asset_url,
                "filename": filename,
                "media_type": media_type,
                "path": relative_asset.as_posix(),
                "content_hash": hashlib.sha256(asset_body).hexdigest(),
                "byte_size": len(asset_body),
                "relationship": candidate["relationship"],
                "alt": candidate["alt"],
                "caption": candidate["caption"],
            }
            asset_records.append(asset_record)
            asset_item.update(
                status="captured", path=relative_asset.as_posix(), byte_size=len(asset_body)
            )
            report["assets"].append(asset_item)

        if depth < max_depth:
            for discovered_url in _parse_links(parser, url):
                discovered_key = _normalize_url(discovered_url)
                if discovered_key in queued:
                    report["pages"].append(
                        {
                            "url": discovered_url,
                            "depth": depth + 1,
                            "discovered_by": url,
                            "status": "skipped",
                            "reason": "duplicate normalized URL",
                        }
                    )
                    continue
                queued.add(discovered_key)
                queue.append((discovered_url, depth + 1, url))
        else:
            for discovered_url in _parse_links(parser, url):
                discovered_key = _normalize_url(discovered_url)
                if discovered_key in queued:
                    reason = "duplicate normalized URL"
                else:
                    queued.add(discovered_key)
                    reason = (
                        "link-depth limit reached"
                        if _within_boundary(discovered_url, boundary_url)
                        else "outside configured site boundary"
                    )
                report["pages"].append(
                    {
                        "url": discovered_url,
                        "depth": depth + 1,
                        "discovered_by": url,
                        "status": "skipped",
                        "reason": reason,
                    }
                )

    seed_records = {
        candidate: next(
            (
                entry
                for entry in report["pages"]
                if entry["url"] == candidate and entry["status"] == "captured"
            ),
            None,
        )
        for candidate in seed_urls
    }
    primary_seed_record = seed_records.get(seed_url)
    seed_record = primary_seed_record
    if seed_record is None:
        seed_record = next((record for record in seed_records.values() if record), None)
    if seed_record:
        seed_page = output / seed_record["path"]
        metadata = json.loads(
            seed_page.with_name(f"{seed_page.stem}.metadata.json").read_text(encoding="utf-8")
        )
        (pages_root / "metadata.json").write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    (output / "assets.json").write_text(
        json.dumps(asset_records, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (output / "crawl-report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    if seed_record is None:
        failures = [
            next(
                (page["reason"] for page in report["pages"] if page.get("url") == candidate),
                "seed page was not captured",
            )
            for candidate in seed_urls
        ]
        raise CaptureError(f"no seed could be captured: {'; '.join(failures)}")
    snapshot = {
        "snapshot_id": snapshot_id,
        "source_url": seed_url,
        "source_urls": seed_urls,
        "fetched_at": next(
            (
                page["fetched_at"]
                for page in report["pages"]
                if page.get("url") in seed_urls and page["status"] == "captured"
            ),
            datetime.now(UTC).isoformat(),
        ),
        "pages_captured": sum(page["status"] == "captured" for page in report["pages"]),
        "page_limit": max_pages,
        "depth_limit": max_depth,
        "time_limit_seconds": max_seconds,
    }
    if primary_seed_record:
        snapshot["response_status"] = primary_seed_record["response_status"]
        snapshot["content_hash"] = primary_seed_record["content_hash"]
    (output / "snapshot.json").write_text(
        json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return output
