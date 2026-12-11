#!/usr/bin/env python3
"""Generate per-company static maintenance document roots from a CSV."""

import argparse
import csv
import html
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote


BASE_FIELDS = ["directory", "company_name", "domains", "contact_email", "contact_phone"]
FIELDS = BASE_FIELDS + ["message"]
DIRECTORY = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}\Z")
DOMAIN = re.compile(r"(?=.{1,253}\Z)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
HTACCESS = """ErrorDocument 503 /index.html
RewriteEngine On
# A missing robots.txt must return 404, never 503.
RewriteRule ^robots\\.txt$ - [END]
# The internal error-page request keeps the original 503 status.
RewriteCond %{ENV:REDIRECT_STATUS} ^503$
RewriteRule ^index\\.html$ - [END]
RewriteRule ^ - [R=503,L]
"""


def read_clients(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames not in (BASE_FIELDS, FIELDS):
            raise ValueError("CSV columns must be: " + ", ".join(FIELDS))
        clients, directories, domains_seen = [], set(), set()
        for line, raw in enumerate(reader, 2):
            if None in raw:
                raise ValueError(f"row {line}: too many columns")
            row = {key: (raw.get(key) or "").strip() for key in FIELDS}
            directory = row["directory"]
            if not DIRECTORY.fullmatch(directory) or directory in directories:
                raise ValueError(f"row {line}: invalid or duplicate directory: {directory!r}")
            if not row["company_name"]:
                raise ValueError(f"row {line}: company_name is required")
            email, phone = row["contact_email"], row["contact_phone"]
            if not email and not phone:
                raise ValueError(f"row {line}: email or phone is required")
            if email and (not re.fullmatch(r"[^\s@<>\"']+@[^\s@<>\"']+\.[^\s@<>\"']+", email)):
                raise ValueError(f"row {line}: invalid contact_email")
            if phone and not re.fullmatch(r"[0-9+() .-]+", phone):
                raise ValueError(f"row {line}: invalid contact_phone")
            domains = [domain.strip().lower() for domain in row["domains"].split("|")]
            if any(not DOMAIN.fullmatch(domain) for domain in domains):
                raise ValueError(f"row {line}: invalid domains; separate multiple domains with |")
            for domain in domains:
                if domain in domains_seen:
                    raise ValueError(f"row {line}: duplicate domain: {domain}")
                domains_seen.add(domain)
            directories.add(directory)
            clients.append({**row, "domains": domains})
    if not clients:
        raise ValueError("CSV has no clients")
    return clients


def render(client):
    name = html.escape(client["company_name"])
    message = client["message"]
    message_html = (html.escape(message).replace("\n", "<br>\n    ") if message else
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
    contact_html = "\n        ".join(contacts)
    return f"""<!doctype html>
<html lang="ja">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>メンテナンス中 | {name}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; min-height: 100vh; display: grid; place-items: center;
      padding: 24px; color: #242424; background: #f7f7f7;
      font-family: -apple-system, BlinkMacSystemFont, "Hiragino Kaku Gothic ProN", Meiryo, sans-serif; }}
    main {{ width: min(100%, 640px); padding: clamp(28px, 6vw, 56px);
      background: white; border: 1px solid #ddd; border-radius: 8px; }}
    h1 {{ font-size: clamp(24px, 5vw, 32px); line-height: 1.4; }}
    p, li {{ line-height: 1.8; }}
    ul {{ padding-left: 1.5em; overflow-wrap: anywhere; }}
    a {{ color: #0645ad; }}
  </style>
</head>
<body>
  <main>
    <p>{name}</p>
    <h1>ただいまメンテナンス中です。</h1>
    <p>{message_html}</p>
    <section aria-label="お問い合わせ">
      <h2>お問い合わせ</h2>
      <ul>
        {contact_html}
      </ul>
    </section>
  </main>
</body>
</html>
"""


def generate(csv_path, output):
    clients = read_clients(csv_path)
    if output.is_symlink():
        raise ValueError("output must not be a symlink")
    output = output.resolve()
    if output == output.parent:
        raise ValueError("invalid output path")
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
            (directory / "index.html").write_text(render(client), encoding="utf-8")
            (directory / ".htaccess").write_text(HTACCESS, encoding="utf-8")
        (stage / ".maintenance-generated").write_text("generated\n", encoding="utf-8")
        if output.exists():
            backup = Path(tempfile.mkdtemp(prefix=".maintenance-old-", dir=output.parent))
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
            shutil.rmtree(backup)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return len(clients)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path(__file__).with_name("clients.csv"))
    parser.add_argument("--output", type=Path, default=Path(__file__).with_name("dist"))
    args = parser.parse_args()
    try:
        count = generate(args.csv, args.output)
    except (OSError, ValueError) as error:
        parser.exit(1, f"Error: {error}\n")
    output = args.output.resolve()
    print(f"Generated {count} company directories in {output}")
    print("Directories: " + ", ".join(sorted(path.name for path in output.iterdir() if path.is_dir())))
    return 0


if __name__ == "__main__":
    sys.exit(main())
