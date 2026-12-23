#!/usr/bin/env python3
"""Fetch site names and logo candidates for maintenance-page clients."""

import argparse
import csv
import json
import math
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from generate_maintenance import IMAGE_MIME_TYPES, MAX_LOGO_BYTES, find_sources, read_clients, validate_logo


MAX_HTML_BYTES = 2 * 1024 * 1024
MAX_CANDIDATES = 5
REPORT_FIELDS = [
    "directory", "company_name", "fetched_site_name", "name_source", "page_title",
    "page_url", "logo_status", "logo_file", "logo_source", "logo_url", "notes",
]
VOID_ELEMENTS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
LOGO_HINT = re.compile(r"logo|ロゴ", re.IGNORECASE)


def image_extension(data):
    header = data[:16]
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if header.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return ".webp"
    return None


def clean_text(value):
    return " ".join(value.split())


class SiteParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.names = {}
        self.jsonld_names = {}
        self.title_parts = []
        self.in_title = False
        self.stack = []
        self.jsonld_parts = None
        self.candidates = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "title" and self.stack and self.stack[-1][0] == "head":
            self.in_title = True
        if tag == "script" and (attrs.get("type") or "").lower().split(";")[0].strip() == "application/ld+json":
            self.jsonld_parts = []
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            value = attrs.get("content") or ""
            if key in {"og:site_name", "application-name"} and value:
                self.names.setdefault(key, clean_text(value))
            if key == "og:image":
                self.add_candidate(value, 3, 0, "meta:og:image")
        if tag == "link":
            rel = (attrs.get("rel") or "").lower().split()
            href = attrs.get("href") or ""
            if "apple-touch-icon" in rel:
                self.add_candidate(href, 2, 0, "link:apple-touch-icon")
        if tag == "img":
            src = attrs.get("src") or attrs.get("data-src") or ""
            own_hint = " ".join(attrs.get(key) or "" for key in ("id", "class", "alt", "src", "data-src"))
            own_match = bool(LOGO_HINT.search(own_hint))
            ancestor_match = any(hint for _, hint in self.stack)
            if own_match or ancestor_match:
                score = 3 * own_match + 2 * ancestor_match + any(name == "header" for name, _ in self.stack)
                self.add_candidate(src, 1, score, "img:logo")
        if tag not in VOID_ELEMENTS:
            ancestor_hint = " ".join(attrs.get(key) or "" for key in ("id", "class", "aria-label"))
            self.stack.append((tag, bool(LOGO_HINT.search(ancestor_hint))))

    def handle_endtag(self, tag):
        if tag == "title":
            self.in_title = False
        if tag == "script" and self.jsonld_parts is not None:
            try:
                self.add_jsonld(json.loads("".join(self.jsonld_parts)))
            except (ValueError, TypeError):
                pass
            self.jsonld_parts = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.in_title:
            self.title_parts.append(data)
        if self.jsonld_parts is not None:
            self.jsonld_parts.append(data)

    def add_candidate(self, value, priority, score, source):
        if isinstance(value, str) and value.strip():
            self.candidates.append((priority, -score, value.strip(), source))

    def add_jsonld(self, value):
        if isinstance(value, list):
            for item in value:
                self.add_jsonld(item)
            return
        if not isinstance(value, dict):
            return
        types = value.get("@type", [])
        if isinstance(types, str):
            types = [types]
        types = {kind.rsplit("/", 1)[-1].rsplit("#", 1)[-1] for kind in types if isinstance(kind, str)}
        name = value.get("name")
        if "Organization" in types:
            if isinstance(name, str) and clean_text(name):
                self.jsonld_names.setdefault("organization", clean_text(name))
        if "WebSite" in types and isinstance(name, str) and clean_text(name):
            self.jsonld_names.setdefault("website", clean_text(name))
        logo = value.get("logo")
        if logo is not None:
            for item in logo if isinstance(logo, list) else [logo]:
                if isinstance(item, dict):
                    item = item.get("url") or item.get("contentUrl")
                self.add_candidate(item, 0, 0, "json-ld:logo")
        for key, item in value.items():
            if key not in {"logo", "image"} and isinstance(item, (dict, list)):
                self.add_jsonld(item)

    @property
    def head_title(self):
        return clean_text("".join(self.title_parts))

    @property
    def metadata_name(self):
        if self.names.get("og:site_name"):
            return self.names["og:site_name"], "meta:og:site_name"
        for key in ("organization", "website"):
            if self.jsonld_names.get(key):
                return self.jsonld_names[key], f"json-ld:{key}"
        if self.names.get("application-name"):
            return self.names["application-name"], "meta:application-name"
        return "", ""

    @property
    def page_title(self):
        return self.head_title or self.metadata_name[0]

    @property
    def site_name(self):
        return self.metadata_name[0] or self.head_title

    @property
    def name_source(self):
        return self.metadata_name[1] or ("title" if self.head_title else "")


class Fetcher:
    def __init__(self, timeout, delay):
        self.timeout = timeout
        self.delay = delay
        self.last_request = None

    def get(self, url, limit):
        if urlsplit(url).scheme not in {"http", "https"}:
            raise ValueError("unsupported URL scheme")
        if self.last_request is not None:
            time.sleep(max(0, self.delay - (time.monotonic() - self.last_request)))
        self.last_request = time.monotonic()
        request = Request(url, headers={"User-Agent": "MaintenanceSiteInfoFetcher/1.0"})
        with urlopen(request, timeout=self.timeout) as response:
            if urlsplit(response.url).scheme not in {"http", "https"}:
                raise ValueError("redirected to an unsupported URL scheme")
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError(f"response exceeds {limit} bytes")
            return data, response.url, response.headers


def decode_html(data, headers):
    match = re.search(rb"<meta\b[^>]*\bcharset\s*=\s*['\"]?([a-zA-Z0-9_-]+)", data[:4096], re.I)
    meta_charset = match.group(1).decode("ascii") if match else None
    charsets = [headers.get_content_charset(), meta_charset, "utf-8", "shift_jis"]
    for charset in charsets:
        if not charset:
            continue
        try:
            return data.decode(charset)
        except (LookupError, UnicodeError):
            continue
    raise ValueError("page cannot be decoded with HTTP charset, HTML charset, UTF-8, or Shift_JIS")


def candidate_urls(parser, page_url):
    seen = set()
    for _, _, candidate, source in sorted(parser.candidates, key=lambda item: item[:2]):
        url = urljoin(page_url, candidate)
        if urlsplit(url).scheme not in {"http", "https"} or url in seen:
            continue
        seen.add(url)
        yield url, source


def save_logo(folder, data, extension):
    created_folder = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("logo" + extension)
    created_file = False
    try:
        # Exclusive creation protects an existing logo, including one added during a run.
        with path.open("xb") as stream:
            created_file = True
            stream.write(data)
        validate_logo(path)
    except (OSError, ValueError):
        if created_file:
            path.unlink(missing_ok=True)
        if created_folder:
            try:
                folder.rmdir()
            except OSError:
                pass
        raise
    return path


def unsupported_image_reason(data):
    header = data[:256].lstrip().lower()
    if header.startswith(b"\x00\x00\x01\x00"):
        return "ICO is unsupported"
    if header.startswith(b"<svg") or (header.startswith(b"<?xml") and b"<svg" in header):
        return "SVG is unsupported"
    return "unsupported image format"


def fetch_client(client, csv_path, fetcher):
    result = dict.fromkeys(REPORT_FIELDS, "")
    result.update(directory=client["directory"], company_name=client["site_name"], logo_status="site not reachable")
    page_errors = []
    logo_errors = []
    loaded_page = False
    attempted_images = 0
    for domain in client["domains"]:
        if attempted_images >= MAX_CANDIDATES:
            break
        for scheme in ("https", "http"):
            page_url = f"{scheme}://{domain}/"
            try:
                data, final_url, headers = fetcher.get(page_url, MAX_HTML_BYTES)
                page_html = decode_html(data, headers)
            except (OSError, ValueError) as error:
                page_errors.append(f"{page_url}: {error}")
                continue
            loaded_page = True
            parser = SiteParser()
            parser.feed(page_html)
            page_info = {
                "fetched_site_name": parser.site_name,
                "name_source": parser.name_source,
                "page_title": parser.page_title,
                "page_url": final_url,
            }
            if not result["page_url"]:
                result.update(page_info)
            candidates = candidate_urls(parser, final_url)
            for image_url, source in list(candidates)[:MAX_CANDIDATES - attempted_images]:
                attempted_images += 1
                try:
                    image, final_image_url, _ = fetcher.get(image_url, MAX_LOGO_BYTES)
                    extension = image_extension(image)
                    if extension not in IMAGE_MIME_TYPES:
                        raise ValueError(unsupported_image_reason(image))
                    path = save_logo(csv_path.parent / "assets" / client["directory"], image, extension)
                except (OSError, ValueError) as error:
                    logo_errors.append(f"{image_url}: {error}")
                    continue
                result.update(page_info)
                result["logo_file"] = str(path.relative_to(csv_path.parent))
                result["logo_status"] = "saved"
                result["logo_source"] = source
                result["logo_url"] = final_image_url
                result["notes"] = "; ".join(page_errors + logo_errors)
                return result
            # A successful HTTPS page is authoritative; try the next domain if needed.
            break
    if loaded_page:
        result["logo_status"] = "not found"
        reasons = page_errors + logo_errors
        if not attempted_images:
            reasons.append("No supported logo candidate found")
        if attempted_images >= MAX_CANDIDATES:
            reasons.append("Reached the limit of 5 logo candidates")
        result["notes"] = "; ".join(reasons)
    else:
        result["notes"] = "; ".join(page_errors)
    return result


def run(csv_path, report_path, selected, timeout, delay):
    if not math.isfinite(timeout) or timeout <= 0:
        raise ValueError("--timeout must be a positive number")
    if not math.isfinite(delay) or delay < 0:
        raise ValueError("--delay must be a non-negative number")
    if report_path.resolve() == csv_path.resolve():
        raise ValueError("report must not overwrite the company CSV")
    if report_path.is_symlink():
        raise ValueError("report must not be a symlink")
    logos = find_sources(csv_path.parent / "assets", "logo")
    custom_pages = find_sources(csv_path.parent / "custom-html", "custom HTML")
    clients = read_clients(csv_path, custom_pages)
    known = {client["directory"] for client in clients}
    unknown = set(selected) - known
    if unknown:
        raise ValueError("unknown --directory: " + ", ".join(sorted(unknown)))
    fetcher = Fetcher(timeout, delay)
    rows = []
    for client in clients:
        directory = client["directory"]
        if selected and directory not in selected:
            continue
        if directory in custom_pages or directory in logos:
            row = dict.fromkeys(REPORT_FIELDS, "")
            row.update(directory=directory, company_name=client["site_name"])
            if directory in custom_pages:
                row["logo_status"] = "skipped: custom HTML"
                row["notes"] = "Custom HTML does not use a logo"
            else:
                row["logo_status"] = "skipped: existing logo"
                row["logo_file"] = str(logos[directory].relative_to(csv_path.parent))
                row["notes"] = "Existing logo was not overwritten"
        else:
            row = fetch_client(client, csv_path, fetcher)
        rows.append(row)
        print(f"{directory}: {row['logo_status']}" + (f" ({row['notes']})" if row["notes"] else ""))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=REPORT_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path(__file__).with_name("clients.csv"))
    parser.add_argument("--report", type=Path, help="defaults to fetched-info.csv beside --csv")
    parser.add_argument("--directory", action="append", default=[], help="repeat to select companies")
    parser.add_argument("--timeout", type=float, default=15)
    parser.add_argument("--delay", type=float, default=1)
    args = parser.parse_args()
    report = args.report or args.csv.with_name("fetched-info.csv")
    try:
        count = run(args.csv, report, args.directory, args.timeout, args.delay)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")
    print(f"Wrote {count} results to {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
