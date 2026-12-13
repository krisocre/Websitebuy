"""Serve the RatingFixed.ca homepage and its private, local inquiry inbox."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import socket
import sqlite3
import sys
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4
import webbrowser


ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
SITE_KEY = hashlib.sha256(str(ROOT).encode()).hexdigest()[:24]
PUBLIC_FILES = {"/": "index.html", "/index.html": "index.html",
                "/style.css": "style.css", "/packages.js": "packages.js",
                "/robots.txt": "robots.txt", "/sitemap.xml": "sitemap.xml"}
ASSET_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".svg", ".avif", ".ico", ".woff2"}
UNIT_PRICE_CAD = 20
MAX_BODY_BYTES = 16 * 1024
EMAIL = re.compile(r"[\w!#$%&'*+/=?^`{|}~.-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+", re.ASCII)
SCHEMA = """CREATE TABLE IF NOT EXISTS inquiries (
    request_id TEXT PRIMARY KEY, reference TEXT NOT NULL UNIQUE, received_utc TEXT NOT NULL,
    quantity INTEGER NOT NULL, frequency TEXT NOT NULL, total_cad INTEGER NOT NULL,
    business TEXT NOT NULL, email TEXT NOT NULL, question TEXT NOT NULL
)"""


def database_path():
    override = os.environ.get("RATINGFIXED_DB_PATH") or os.environ.get("REVIEWMARKETPLACE_DB_PATH")
    app_data = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME")
    base = Path(app_data) if app_data else Path.home() / ".local" / "share"
    legacy_directory = base / "ReviewMarketplace"
    directory = legacy_directory if legacy_directory.is_dir() else base / "RatingFixed"
    path = (Path(override) if override else directory / "inquiries.sqlite3").resolve()
    if path.is_relative_to(ROOT):
        raise ValueError("The inquiry database must be outside the website directory.")
    return path


def initialize_database(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(SCHEMA)


def validate_inquiry(data):
    if not isinstance(data, dict):
        raise ValueError("Send an inquiry as a JSON object.")
    if data.keys() - {"requestId", "quantity", "frequency", "business", "email", "question"}:
        raise ValueError("The inquiry contains an unrecognized field.")
    quantity, frequency = data.get("quantity"), data.get("frequency")
    if type(quantity) is not int or quantity not in (1, 5, 20, 100):
        raise ValueError("Choose a package of 1, 5, 20 or 100 reviews.")
    if frequency not in ("once", "monthly"):
        raise ValueError("Choose a one-time or monthly package.")
    try:
        request_id = str(UUID(data["requestId"]))
    except (KeyError, ValueError, AttributeError, TypeError):
        raise ValueError("The inquiry needs a valid request ID.") from None

    def field(name, minimum, maximum):
        value = data.get(name, "")
        if not isinstance(value, str):
            raise ValueError(f"Enter a valid {name}.")
        value = value.strip()
        if not minimum <= len(value) <= maximum:
            raise ValueError(f"The {name} field must be between {minimum} and {maximum} characters.")
        for ch in value:
            if ord(ch) < 32 and not (name == "question" and ch in "\t\r\n"):
                raise ValueError(f"Remove control characters from the {name} field.")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError(f"The {name} field contains an invalid character.") from None
        return value

    business = field("business", 2, 300)
    email = field("email", 3, 254)
    mailbox = email.partition("@")[0]
    if not EMAIL.fullmatch(email) or len(mailbox) > 64 or mailbox.startswith(".") or mailbox.endswith(".") or ".." in mailbox:
        raise ValueError("Enter a valid email address.")
    question = field("question", 0, 1200)
    return request_id, (quantity, frequency, business, email, question)


class InquiryConflict(Exception):
    pass


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def save_inquiry(path, request_id, fields):
    quantity, frequency, business, email, question = fields
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT reference,quantity,frequency,business,email,question FROM inquiries WHERE request_id=?",
            (request_id,)
        ).fetchone()
        if existing:
            if existing[1:] != fields:
                raise InquiryConflict
            return existing[0], False
        reference = "RF-" + uuid4().hex[:16].upper()
        received = datetime.now(timezone.utc).isoformat(timespec="seconds")
        db.execute(
            "INSERT INTO inquiries (request_id,reference,received_utc,quantity,frequency,total_cad,"
            "business,email,question) VALUES (?,?,?,?,?,?,?,?,?)",
            (request_id, reference, received, quantity, frequency, quantity * UNIT_PRICE_CAD,
             business, email, question),
        )
        return reference, True


def public_file(url):
    path = unquote(urlsplit(url).path)
    if path in PUBLIC_FILES:
        candidate = ROOT / PUBLIC_FILES[path]
        return candidate if candidate.resolve() == candidate else None
    if path == "/blog/":
        path = "/blog/index.html"
    if re.fullmatch(r"/blog/(?:[a-z0-9]+(?:-[a-z0-9]+)*\.html|blog\.css)", path):
        candidate = ROOT / path.lstrip("/")
        return candidate if candidate.resolve() == candidate else None
    if not path.startswith("/assets/"):
        return None
    parts = path[len("/assets/"):].split("/")
    if any(not part or part.startswith(".") or any(c in part for c in "\\:\0") for part in parts):
        return None
    candidate = ASSETS.joinpath(*parts)
    if not candidate.resolve().is_relative_to(ASSETS) or candidate.resolve() != candidate:
        return None
    if candidate.suffix.lower() in ASSET_EXTENSIONS or candidate.name.endswith("-OFL.txt"):
        return candidate
    return None


class HomepageHandler(BaseHTTPRequestHandler):
    server_version = "RatingFixed"

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def valid_host(self):
        port = self.server.server_port
        hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
        if port == 80:
            hosts.update(("localhost", "127.0.0.1"))
        supplied = self.headers.get_all("Host", [])
        return len(supplied) == 1 and supplied[0] in hosts

    def respond(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-RatingFixed-Site", SITE_KEY)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def json_response(self, status, data):
        self.respond(status, json.dumps(data).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        if not self.valid_host():
            return self.json_response(403, {"error": "Open the homepage through its localhost address."})
        try:
            file = public_file(self.path)
            if file and file.is_file():
                content = file.read_bytes()
                kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
                if kind.startswith("text/"):
                    kind += "; charset=utf-8"
                return self.respond(200, content, kind)
        except (ValueError, OSError):
            pass
        self.json_response(404, {"error": "Page not found."})

    do_HEAD = do_GET

    def do_POST(self):
        if self.path != "/api/inquiries":
            return self.json_response(404, {"error": "Page not found."})
        if not self.valid_host() or self.headers.get_all("Origin", []) != ["http://" + self.headers.get("Host", "")]:
            return self.json_response(403, {"error": "Open the homepage locally to send an inquiry."})
        if self.headers.get_content_type() != "application/json":
            return self.json_response(415, {"error": "Use application/json to send an inquiry."})
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,12}", lengths[0]):
            return self.json_response(400, {"error": "A valid body length is required."})
        length = int(lengths[0])
        if length > MAX_BODY_BYTES:
            return self.json_response(413, {"error": "The inquiry is too large."})
        try:
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeError, ValueError, RecursionError, TimeoutError):
            return self.json_response(400, {"error": "Send a complete, valid JSON inquiry."})
        try:
            request_id, fields = validate_inquiry(data)
            reference, created = save_inquiry(self.server.db_path, request_id, fields)
        except ValueError as exc:
            return self.json_response(400, {"error": str(exc)})
        except InquiryConflict:
            return self.json_response(409, {"error": "A different inquiry already uses this request ID."})
        except sqlite3.Error:
            return self.json_response(503, {"error": "The local inbox is unavailable. Please retry this inquiry."})
        self.json_response(201 if created else 200, {"reference": reference})


def print_inbox(path):
    print(f"RatingFixed.ca local inquiry inbox   {path}")
    if not path.exists():
        print("No inquiries yet.")
        return
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT received_utc,reference,quantity,frequency,total_cad,business,email,question "
                          "FROM inquiries ORDER BY received_utc DESC, rowid DESC")
        count = 0
        for date, reference, qty, frequency, total, business, email, question in rows:
            print(f"\n{date}  {reference}\n  {qty} review(s) | {frequency} | ${total:,} CAD")
            for label, value in (("Business", business), ("Email", email), ("Question", question)):
                if value:
                    # Quoting escapes control sequences, newlines and bidirectional controls.
                    print(f"  {label}: {json.dumps(value, ensure_ascii=True)}")
            count += 1
        print(f"\n{count} {'inquiry' if count == 1 else 'inquiries'}.")


def existing_site(port):
    connection = HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        connection.request("HEAD", "/")
        response = connection.getresponse()
        site = response.getheader("X-RatingFixed-Site") or response.getheader("X-ReviewMarketplace-Site")
        return response.status == HTTPStatus.OK and site == SITE_KEY
    except (OSError, ValueError, HTTPException):
        return False
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--inbox", action="store_true", help="show inquiries on this computer")
    mode.add_argument("--open", action="store_true", help="open this site in the default browser")
    args = parser.parse_args()
    path = database_path()
    if args.inbox:
        print_inbox(path)
        return
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    url = f"http://127.0.0.1:{args.port}/"
    try:
        server = LocalServer(("127.0.0.1", args.port), HomepageHandler)
    except OSError:
        if args.open and existing_site(args.port):
            print(f"Opening the running RatingFixed.ca homepage at {url}")
            webbrowser.open(url)
            return
        raise
    with server:
        initialize_database(path)
        server.db_path = path
        print(f"RatingFixed.ca   {url}\nLeave this window open while using the homepage. Press Ctrl+C to stop.", flush=True)
        if args.open:
            webbrowser.open(url)
        server.serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(f"Unable to open RatingFixed.ca: {exc}", file=sys.stderr)
        sys.exit(1)
