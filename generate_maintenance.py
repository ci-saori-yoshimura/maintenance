#!/usr/bin/env python3
"""Generate per-company static maintenance document roots from a CSV."""

import argparse
import base64
import csv
import html
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote


BASE_FIELDS = ["directory", "site_name", "domains", "contact_email", "contact_phone"]
MESSAGE_FIELDS = BASE_FIELDS + ["message"]
HEADING_FIELDS = MESSAGE_FIELDS + ["heading"]
FIELDS = HEADING_FIELDS + ["contact_fax", "work_schedule"]
DIRECTORY = re.compile(r"[a-z0-9][a-z0-9_-]{0,199}\Z")
DOMAIN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
PUBLIC_DOMAIN = rf"(?:{HOST_LABEL}\.)+[A-Za-z](?:[A-Za-z0-9-]{{0,61}}[A-Za-z0-9])"
MESSAGE_DOMAIN = re.compile(rf"(?=.{{1,253}}\Z){PUBLIC_DOMAIN}\Z")
MESSAGE_LINK = re.compile(
    r'(?P<url>https?://[A-Za-z0-9](?:(?!["\'<>])[!-~])*)'
    r'|(?P<email>(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+)'
)
BARE_DOMAIN = re.compile(rf"(?<![A-Za-z0-9._%+@＠-]){PUBLIC_DOMAIN}(?![A-Za-z0-9.-])")
EMAIL_LIKE = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+[@＠][A-Za-z0-9.-]+")
URL_SCHEME = re.compile(r"https?://")
IMAGE_MIME_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
MAX_LOGO_BYTES = 1024 * 1024
HTACCESS_START = """ErrorDocument 503 /index.html
RewriteEngine On
# A missing robots.txt must return 404, never 503.
RewriteRule ^robots\\.txt$ - [END]
"""
HTACCESS_END = """# The internal error-page request keeps the original 503 status.
RewriteCond %{ENV:REDIRECT_STATUS} ^503$
RewriteRule ^index\\.html$ - [END]
RewriteRule ^ - [R=503,L]
"""


def find_sources(folder, label):
    if folder.is_symlink():
        raise ValueError(f"{label} must be a directory: {folder}")
    if not folder.exists():
        return {}
    if not folder.is_dir():
        raise ValueError(f"{label} must be a directory: {folder}")
    sources = {}
    for company_folder in folder.iterdir():
        if company_folder.name in {".DS_Store", ".gitkeep"}:
            continue
        directory = company_folder.name
        if not DIRECTORY.fullmatch(directory):
            raise ValueError(f"invalid {label} company directory: {directory}")
        if company_folder.is_symlink() or not company_folder.is_dir():
            raise ValueError(f"{label} company source must be a directory: {company_folder}")
        files = [path for path in company_folder.iterdir() if path.name != ".DS_Store"]
        if label == "logo":
            if len(files) != 1 or files[0].stem != "logo" or files[0].suffix.lower() not in IMAGE_MIME_TYPES:
                raise ValueError(f"{company_folder} must contain one logo image named logo.png/jpg/jpeg/gif/webp")
            path = files[0]
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"invalid logo file: {path}")
            validate_logo(path)
        else:
            if len(files) != 1 or files[0].name != "index.html":
                raise ValueError(f"{company_folder} must contain only index.html")
            path = files[0]
            if path.is_symlink() or not path.is_file():
                raise ValueError(f"invalid custom HTML file: {path}")
        sources[directory] = path
    return sources


def validate_logo(path):
    if not 0 < path.stat().st_size <= MAX_LOGO_BYTES:
        raise ValueError(f"logo must be between 1 byte and 1 MiB: {path}")
    with path.open("rb") as stream:
        header = stream.read(16)
    suffix = path.suffix.lower()
    valid = {
        ".png": header.startswith(b"\x89PNG\r\n\x1a\n"),
        ".jpg": header.startswith(b"\xff\xd8\xff"),
        ".jpeg": header.startswith(b"\xff\xd8\xff"),
        ".gif": header.startswith((b"GIF87a", b"GIF89a")),
        ".webp": header.startswith(b"RIFF") and header[8:12] == b"WEBP",
    }
    if not valid[suffix]:
        raise ValueError(f"logo contents do not match its extension: {path}")


def logo_data_uri(path):
    mime_type = IMAGE_MIME_TYPES[path.suffix.lower()]
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:{mime_type};base64,{encoded}"


def read_clients(path, custom_directories=(), validate_display=True):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError("CSV has no header row")
        headers = [name.strip() for name in reader.fieldnames]
        if "" in headers:
            raise ValueError("CSV header has an empty column name")
        duplicates = list(dict.fromkeys(name for name in headers if headers.count(name) > 1))
        if duplicates:
            raise ValueError("CSV header has duplicate columns: " + ", ".join(duplicates))
        unknown = [name for name in headers if name not in FIELDS]
        if unknown:
            raise ValueError(
                "CSV header has unknown columns: " + ", ".join(unknown)
                + " (allowed: " + ", ".join(FIELDS) + ")"
            )
        if "domains" not in headers:
            raise ValueError("CSV header is missing required columns: domains")
        reader.fieldnames = headers
        clients, directories, domains_seen = [], {}, set()
        for line, raw in enumerate(reader, 2):
            if None in raw:
                raise ValueError(f"row {line}: too many columns")
            row = {key: (raw.get(key) or "").strip() for key in FIELDS}
            domains = [domain.strip().lower().rstrip("/") for domain in row["domains"].split("|")]
            for domain in domains:
                if any(ord(char) > 127 for char in domain):
                    raise ValueError(f"row {line}: Japanese (non-ASCII) domains are not supported: {domain}")
                if "/" in domain:
                    raise ValueError(
                        f"row {line}: domains must not contain a path; write only the domain "
                        f"(e.g. example.com, not example.com/shop): {domain}"
                    )
                if not DOMAIN.fullmatch(domain):
                    raise ValueError(f"row {line}: invalid domains; separate multiple domains with |")
                if domain in domains_seen:
                    raise ValueError(f"row {line}: duplicate domain: {domain}")
                domains_seen.add(domain)
            generated = not row["directory"]
            directory = domains[0].replace(".", "-") if generated else row["directory"]
            if generated and len(directory) > 200:
                raise ValueError(
                    f"row {line}: directory generated from domains is too long: "
                    f"{directory}; set the directory column by hand"
                )
            if not DIRECTORY.fullmatch(directory):
                raise ValueError(f"row {line}: invalid or duplicate directory: {directory!r}")
            if directory in directories:
                previous_line, previous_generated = directories[directory]
                if generated or previous_generated:
                    generated_line = line if generated else previous_line
                    raise ValueError(
                        f"row {generated_line}: directory generated from domains is already used: "
                        f"{directory}; set the directory column by hand"
                    )
                raise ValueError(f"row {line}: invalid or duplicate directory: {directory!r}")
            row["directory"] = directory
            custom = directory in custom_directories or not validate_display
            email, phone, fax = row["contact_email"], row["contact_phone"], row["contact_fax"]
            if not custom and email and (not re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+", email)):
                raise ValueError(f"row {line}: invalid contact_email")
            if not custom and phone and not re.fullmatch(r"[0-9+() .-]+", phone):
                raise ValueError(f"row {line}: invalid contact_phone")
            if not custom and fax and not re.fullmatch(r"[0-9+() .-]+", fax):
                raise ValueError(f"row {line}: invalid contact_fax")
            directories[directory] = (line, generated)
            clients.append({**row, "domains": domains})
    if not clients:
        raise ValueError("CSV has no clients")
    return clients


def message_links(message):
    links = []
    position = 0
    while True:
        match = MESSAGE_LINK.search(message, position)
        if match is None:
            break
        start = match.start()
        if match.group("url"):
            candidate = match.group("url")
            brackets = []
            end = len(candidate)
            for index, char in enumerate(candidate):
                if char in "([":
                    brackets.append(char)
                elif char in ")]":
                    opening = "(" if char == ")" else "["
                    if not brackets or brackets[-1] != opening:
                        end = index
                        break
                    brackets.pop()
            value = candidate[:end].rstrip(".,:;!?")
            href = value
        else:
            candidate = match.group("email")
            value = candidate.rstrip(".")
            if not MESSAGE_DOMAIN.fullmatch(value.split("@", 1)[1]):
                position = match.end()
                continue
            href = "mailto:" + value
        links.append((start, start + len(value), href))
        position = start + len(value)
    return links


def render_message(message):
    parts = []
    position = 0
    for start, end, href in message_links(message):
        value = message[start:end]
        parts.append(html.escape(message[position:start]))
        parts.append(f'<a href="{html.escape(href)}">{html.escape(value)}</a>')
        position = end
    parts.append(html.escape(message[position:]))
    return "".join(parts).replace("\n", "<br>\n    ")


def message_link_warnings(message, row, directory):
    linked = message_links(message)
    warnings = []
    patterns = (
        (BARE_DOMAIN, "Add http:// or https:// if this should be a URL link."),
        (EMAIL_LIKE, "Use ASCII @ for an email link.", "Check the email domain."),
        (URL_SCHEME, "Check the URL."),
    )
    for entry in patterns:
        pattern = entry[0]
        for match in pattern.finditer(message):
            if any(match.start() < end and start < match.end() for start, end, _ in linked):
                continue
            if pattern is EMAIL_LIKE:
                detail = entry[1] if "＠" in match.group() else entry[2]
            else:
                detail = entry[1]
            warnings.append((match.start(), f'Warning: CSV row {row} [{directory}] message: '
                           f'"{match.group()}" was not linked. {detail}'))
    return [warning for _, warning in sorted(warnings)]


def render(client, logo_uri=None):
    name = html.escape(client["site_name"])
    title = f"メンテナンス中 | {name}" if name else "メンテナンス中"
    company_html = f"    <p>{name}</p>\n" if name and not logo_uri else ""
    heading = html.escape(client["heading"] or "ただいまメンテナンス中です。")
    message = client["message"]
    message_html = (render_message(message) if message else
                    "ただいまメンテナンスのため一時サービスを停止しております。<br>\n"
                    "    大変ご不便をおかけいたしますが、今しばらくお待ちください。")
    contacts = []
    if client["contact_email"]:
        email = client["contact_email"]
        contacts.append(f'<li><a href="mailto:{quote(email, safe="@.+_-")}">{html.escape(email)}</a></li>')
    if client["contact_phone"]:
        phone = client["contact_phone"]
        tel = re.sub(r"[^0-9+]", "", phone)
        contacts.append(f'<li><a href="tel:{tel}">{html.escape(phone)}</a></li>')
    if client["contact_fax"]:
        contacts.append(f'<li>FAX：{html.escape(client["contact_fax"])}</li>')
    contact_html = "\n        ".join(contacts)
    contact_section = f'''    <section aria-label="お問い合わせ先">
      <h2>【お問い合わせ先】</h2>
      <ul>
        {contact_html}
      </ul>
    </section>
''' if contacts else ""
    schedule = html.escape(client["work_schedule"]).replace("\n", "<br>\n      ")
    schedule_section = f'''    <section aria-label="作業日時">
      <h2>【作業日時】</h2>
      <p>{schedule}</p>
    </section>
''' if schedule else ""
    logo_alt = f"{name}のロゴ" if name else ""
    logo_html = f'    <img class="logo" src="{logo_uri}" alt="{logo_alt}">\n' if logo_uri else ""
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{title}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; min-height: 100vh; display: grid; place-items: center;
      padding: 24px; color: #242424; background: #f7f7f7;
      font-family: -apple-system, BlinkMacSystemFont, "Hiragino Kaku Gothic ProN", Meiryo, sans-serif; }}
    main {{ width: min(100%, 640px); padding: clamp(28px, 6vw, 56px);
      background: white; border: 1px solid #ddd; border-radius: 8px; }}
    h1 {{ font-size: clamp(24px, 5vw, 32px); line-height: 1.4; }}
    .logo {{ display: block; max-width: 100%; max-height: 80px; width: auto; height: auto; object-fit: contain; }}
    p, li {{ line-height: 1.8; }}
    ul {{ padding-left: 1.5em; overflow-wrap: anywhere; }}
    a {{ color: #0645ad; }}
  </style>
</head>
<body>
  <main>
{logo_html}{company_html}    <h1>{heading}</h1>
    <p>{message_html}</p>
{contact_section}{schedule_section}  </main>
</body>
</html>
"""


def generate(csv_path, output):
    assets = find_sources(csv_path.parent / "assets", "logo")
    custom_pages = find_sources(csv_path.parent / "custom-html", "custom HTML")
    clients = read_clients(csv_path, custom_pages)
    warnings = [warning for row, client in enumerate(clients, 2)
                if client["directory"] not in custom_pages
                for warning in message_link_warnings(client["message"], row, client["directory"])]
    directories = {client["directory"] for client in clients}
    for label, sources in (("logo", assets), ("custom HTML", custom_pages)):
        unknown = sources.keys() - directories
        if unknown:
            raise ValueError(f"{label} file has no matching CSV directory: {', '.join(sorted(unknown))}")
    if output.is_symlink():
        raise ValueError("output must not be a symlink")
    output = output.resolve()
    if output == output.parent:
        raise ValueError("invalid output path")
    if output.name == "backups":
        raise ValueError("output directory must not be named backups")
    if output.exists() and not (output / ".maintenance-generated").is_file():
        raise ValueError(f"refusing to replace unmanaged directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".maintenance-stage-", dir=output.parent))
    # The tool may be rerun by another member of the workspace's group.
    os.chmod(stage, 0o775)
    backup = None
    try:
        for client in clients:
            directory = stage / client["directory"]
            directory.mkdir()
            os.chmod(directory, 0o775)
            key = client["directory"]
            if key in custom_pages:
                shutil.copyfile(custom_pages[key], directory / "index.html")
            else:
                logo_uri = logo_data_uri(assets[key]) if key in assets else None
                (directory / "index.html").write_text(render(client, logo_uri), encoding="utf-8")
            (directory / ".htaccess").write_text(HTACCESS_START + HTACCESS_END, encoding="utf-8")
        (stage / ".maintenance-generated").write_text("generated\n", encoding="utf-8")
        if output.exists():
            backup_root = output.parent / "backups" / output.name
            if backup_root.parent.is_symlink() or backup_root.is_symlink():
                raise ValueError(f"backup directory must not be a symlink: {backup_root}")
            backup_root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            backup = Path(tempfile.mkdtemp(prefix=f"{stamp}-", dir=backup_root))
            backup.rmdir()
            output.rename(backup)
        try:
            stage.rename(output)
        except OSError:
            if backup:
                backup.rename(output)
                backup = None
            raise
        if backup:
            print(f"Backup: {backup}")
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return len(clients), warnings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path(__file__).with_name("clients.csv"))
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("dist"))
    args = parser.parse_args()
    try:
        count, warnings = generate(args.csv, args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")
    output = args.output.resolve()
    print(f"Generated {count} company directories in {output}")
    print("Directories: " + ", ".join(sorted(path.name for path in output.iterdir() if path.is_dir())))
    for warning in warnings:
        print(warning)
    return 0


if __name__ == "__main__":
    sys.exit(main())
