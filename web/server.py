#!/usr/bin/env python3
"""Read-only web server and JSON API for the VGAP R-LIST archive.

Uses only the Python standard library: ``ThreadingHTTPServer`` for the HTTP
layer and ``sqlite3`` (opened read-only, one connection per request) for data.

Run::

    python3 web/server.py --host 127.0.0.1 --port 8765

Default database: ``<workspace root>/rlist.db``
Default static dir: ``<directory of this file>/static``
"""

from __future__ import annotations

import argparse
import json
import logging
import mimetypes
import os
import sqlite3
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_LIMIT = 5000
MAX_LIMIT = 20000

WEB_DIR = os.path.dirname(os.path.abspath(__file__))
WORKSPACE_ROOT = os.path.dirname(WEB_DIR)
DEFAULT_DB = os.path.join(WORKSPACE_ROOT, "rlist.db")
DEFAULT_STATIC = os.path.join(WEB_DIR, "static")

# Content types we are willing to serve for static assets.
CONTENT_TYPES = {
    ".html": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".svg": "image/svg+xml",
    ".json": "application/json",
    ".ico": "image/x-icon",
}

PERSON_FIELDS = (
    "person_id",
    "display_name",
    "distinguisher",
    "name_norm",
    "addresses",
    "appearances",
    "first_date",
    "last_date",
    "best_rank",
    "best_rating",
    "max_rating",
    "latest_rank",
    "famehall_appearances",
    "famehall_last_game",
    "nlist_appearances",
)

# ---------------------------------------------------------------------------
# SQL
# ---------------------------------------------------------------------------

# Persons matching the query together with aggregate R-LIST / famehall stats.
# ``{where}`` filters rows of the ``persons`` table.
PERSON_SEARCH_SQL = """
WITH matched AS (
    SELECT id FROM persons WHERE {where}
),
agg AS (
    SELECT e.person_id AS person_id,
           COUNT(*) AS appearances,
           MIN(s.snapshot_date) AS first_date,
           MAX(s.snapshot_date) AS last_date,
           MIN(e.rank) AS best_rank,
           MAX(e.rating) AS max_rating
    FROM rlist_entries e
    JOIN snapshots s ON s.id = e.snapshot_id
    JOIN matched m ON m.id = e.person_id
    GROUP BY e.person_id
),
best AS (
    SELECT person_id, rank, rating FROM (
        SELECT e.person_id AS person_id,
               e.rank AS rank,
               e.rating AS rating,
               ROW_NUMBER() OVER (
                   PARTITION BY e.person_id
                   ORDER BY e.rank ASC, e.rating DESC,
                            s.snapshot_date ASC, s.version ASC
               ) AS rn
        FROM rlist_entries e
        JOIN snapshots s ON s.id = e.snapshot_id
        JOIN matched m ON m.id = e.person_id
    ) WHERE rn = 1
),
latest AS (
    SELECT person_id, rank FROM (
        SELECT e.person_id AS person_id,
               e.rank AS rank,
               ROW_NUMBER() OVER (
                   PARTITION BY e.person_id
                   ORDER BY s.version DESC
               ) AS rn
        FROM rlist_entries e
        JOIN snapshots s ON s.id = e.snapshot_id
        JOIN matched m ON m.id = e.person_id
    ) WHERE rn = 1
),
fh AS (
    SELECT f.person_id AS person_id, COUNT(*) AS cnt
    FROM famehall_entries f
    JOIN matched m ON m.id = f.person_id
    GROUP BY f.person_id
),
fh_last AS (
    SELECT person_id, last_game FROM (
        SELECT f.person_id AS person_id,
               f.last_game AS last_game,
               ROW_NUMBER() OVER (
                   PARTITION BY f.person_id
                   ORDER BY s.version DESC, f.rank ASC
               ) AS rn
        FROM famehall_entries f
        JOIN snapshots s ON s.id = f.snapshot_id
        JOIN matched m ON m.id = f.person_id
        WHERE f.last_game IS NOT NULL AND f.last_game <> ''
    ) WHERE rn = 1
),
nl AS (
    SELECT n.person_id AS person_id, COUNT(*) AS cnt
    FROM nlist_entries n
    JOIN matched m ON m.id = n.person_id
    GROUP BY n.person_id
)
SELECT p.id AS person_id,
       COALESCE(p.display_name, p.name_norm) AS display_name,
       p.distinguisher AS distinguisher,
       p.name_norm AS name_norm,
       COALESCE(a.appearances, 0) AS appearances,
       a.first_date AS first_date,
       a.last_date AS last_date,
       a.best_rank AS best_rank,
       b.rating AS best_rating,
       a.max_rating AS max_rating,
       l.rank AS latest_rank,
       COALESCE(fh.cnt, 0) AS famehall_appearances,
       fl.last_game AS famehall_last_game,
       COALESCE(nl.cnt, 0) AS nlist_appearances
FROM persons p
JOIN matched m ON m.id = p.id
LEFT JOIN agg a ON a.person_id = p.id
LEFT JOIN best b ON b.person_id = p.id
LEFT JOIN latest l ON l.person_id = p.id
LEFT JOIN fh ON fh.person_id = p.id
LEFT JOIN fh_last fl ON fl.person_id = p.id
LEFT JOIN nl ON nl.person_id = p.id
ORDER BY (a.best_rank IS NULL) ASC, a.best_rank ASC,
         COALESCE(a.appearances, 0) DESC, p.display_name ASC
"""

# Best (lowest) R-LIST rank ever for each matched person.
BEST_SQL = """
WITH matched AS (
    SELECT id FROM persons WHERE {where}
),
ranked AS (
    SELECT e.person_id AS person_id,
           e.rank AS rank,
           e.rating AS rating,
           e.address AS address,
           e.games AS games,
           s.id AS snapshot_id,
           s.version AS version,
           s.snapshot_date AS snapshot_date,
           ROW_NUMBER() OVER (
               PARTITION BY e.person_id
               ORDER BY e.rank ASC, e.rating DESC,
                        s.snapshot_date ASC, s.version ASC
           ) AS rn
    FROM rlist_entries e
    JOIN snapshots s ON s.id = e.snapshot_id
    JOIN matched m ON m.id = e.person_id
)
SELECT p.id AS person_id,
       COALESCE(p.display_name, p.name_norm) AS display_name,
       p.distinguisher AS distinguisher,
       p.name_norm AS name_norm,
       (SELECT COUNT(*) FROM rlist_entries e2 WHERE e2.person_id = p.id) AS appearances,
       (SELECT COUNT(*) FROM famehall_entries f2 WHERE f2.person_id = p.id) AS famehall_appearances,
       r.rank AS best_rank,
       r.rating AS best_rating,
       r.snapshot_id AS best_snapshot_id,
       r.version AS best_snapshot_version,
       r.snapshot_date AS best_snapshot_date,
       r.address AS address,
       r.games AS games,
       r.rating AS rating
FROM ranked r
JOIN persons p ON p.id = r.person_id
WHERE r.rn = 1
ORDER BY r.rank ASC, r.rating DESC, p.display_name ASC
LIMIT ?
"""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


class ApiError(Exception):
    """An error that should be rendered as a JSON response."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status = status
        self.payload = {"error": message}
        self.payload.update(extra)


def normalize_query(value):
    """Lower-case, trim and collapse whitespace."""
    if not value:
        return ""
    return " ".join(value.split()).lower()


def like_pattern(normalized_query):
    """Build a ``%...%`` LIKE pattern, escaping ``%``, ``_`` and ``\\``."""
    escaped = (
        normalized_query.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    return f"%{escaped}%"


def first_param(params, name, default=None):
    values = params.get(name)
    if not values:
        return default
    return values[0]


def int_param(params, name, default=None):
    raw = first_param(params, name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ApiError(400, f"invalid integer parameter: {name}")


def limit_param(params):
    value = int_param(params, "limit", DEFAULT_LIMIT)
    if value is None:
        value = DEFAULT_LIMIT
    if value < 1:
        raise ApiError(400, "limit must be a positive integer")
    return min(value, MAX_LIMIT)


def connect_db(path):
    """Open the database read-only (URI mode) with a per-request connection."""
    uri = "file:{}?mode=ro".format(quote(os.path.abspath(path), safe="/"))
    conn = sqlite3.connect(uri, uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def row_to_dict(row):
    return {key: row[key] for key in row.keys()}


def latest_snapshot(conn):
    return conn.execute(
        "SELECT * FROM snapshots ORDER BY version DESC LIMIT 1"
    ).fetchone()


def snapshot_by_version(conn, version):
    if version is None:
        return latest_snapshot(conn)
    return conn.execute(
        "SELECT * FROM snapshots WHERE version = ?", (version,)
    ).fetchone()


def collect_addresses(conn, person_where, person_args):
    """Return ``{person_id: [address, ...]}`` ordered by most recent use."""
    sql = f"""
        SELECT x.person_id AS person_id,
               x.address AS address,
               MAX(x.snapshot_date) AS last_date
        FROM (
            SELECT e.person_id AS person_id,
                   e.address AS address,
                   s.snapshot_date AS snapshot_date
            FROM rlist_entries e
            JOIN snapshots s ON s.id = e.snapshot_id
            WHERE e.address IS NOT NULL AND e.address <> ''
            UNION ALL
            SELECT f.person_id AS person_id,
                   f.address AS address,
                   s.snapshot_date AS snapshot_date
            FROM famehall_entries f
            JOIN snapshots s ON s.id = f.snapshot_id
            WHERE f.address IS NOT NULL AND f.address <> ''
        ) x
        JOIN persons p ON p.id = x.person_id
        WHERE {person_where}
        GROUP BY x.person_id, x.address
        ORDER BY x.person_id ASC, last_date DESC, x.address ASC
    """
    addresses = {}
    for row in conn.execute(sql, person_args):
        addresses.setdefault(row["person_id"], []).append(row["address"])
    return addresses


def person_dict(row, addresses):
    keys = row.keys()
    data = {
        field: row[field]
        for field in PERSON_FIELDS
        if field != "addresses" and field in keys
    }
    data["addresses"] = addresses.get(row["person_id"], [])
    return data


def fetch_person_profile(conn, person_id):
    """Person summary in the same shape as a search ``persons`` item."""
    row = conn.execute(
        """
        SELECT p.id AS person_id,
               COALESCE(p.display_name, p.name_norm) AS display_name,
               p.distinguisher AS distinguisher,
               p.name_norm AS name_norm,
               (SELECT COUNT(*) FROM rlist_entries e
                 WHERE e.person_id = p.id) AS appearances,
               (SELECT MIN(s.snapshot_date) FROM rlist_entries e
                 JOIN snapshots s ON s.id = e.snapshot_id
                 WHERE e.person_id = p.id) AS first_date,
               (SELECT MAX(s.snapshot_date) FROM rlist_entries e
                 JOIN snapshots s ON s.id = e.snapshot_id
                 WHERE e.person_id = p.id) AS last_date,
               (SELECT MIN(e.rank) FROM rlist_entries e
                 WHERE e.person_id = p.id) AS best_rank,
               (SELECT e.rating FROM rlist_entries e
                 JOIN snapshots s ON s.id = e.snapshot_id
                 WHERE e.person_id = p.id
                 ORDER BY e.rank ASC, e.rating DESC,
                          s.snapshot_date ASC, s.version ASC
                 LIMIT 1) AS best_rating,
               (SELECT MAX(e.rating) FROM rlist_entries e
                 WHERE e.person_id = p.id) AS max_rating,
               (SELECT e.rank FROM rlist_entries e
                 JOIN snapshots s ON s.id = e.snapshot_id
                 WHERE e.person_id = p.id
                 ORDER BY s.version DESC LIMIT 1) AS latest_rank,
               (SELECT COUNT(*) FROM famehall_entries f
                 WHERE f.person_id = p.id) AS famehall_appearances,
               (SELECT f.last_game FROM famehall_entries f
                 JOIN snapshots s ON s.id = f.snapshot_id
                 WHERE f.person_id = p.id
                   AND f.last_game IS NOT NULL AND f.last_game <> ''
                 ORDER BY s.version DESC, f.rank ASC
                 LIMIT 1) AS famehall_last_game
        FROM persons p
        WHERE p.id = ?
        """,
        (person_id,),
    ).fetchone()
    if row is None:
        return None
    addresses = collect_addresses(conn, "p.id = ?", (person_id,))
    return person_dict(row, addresses)


def resolve_person_id(conn, params):
    """Resolve the ``person_id`` parameter, optionally from a ``name``."""
    person_id = int_param(params, "person_id")
    if person_id is not None:
        return person_id

    name = first_param(params, "name")
    if name is None or not name.strip():
        raise ApiError(400, "person_id parameter is required")

    normalized = normalize_query(name)
    rows = conn.execute(
        "SELECT id, display_name, distinguisher, name_norm FROM persons "
        "WHERE name_norm = ?",
        (normalized,),
    ).fetchall()
    if not rows:
        rows = conn.execute(
            "SELECT id, display_name, distinguisher, name_norm FROM persons "
            "WHERE name_norm LIKE ? ESCAPE '\\'",
            (like_pattern(normalized),),
        ).fetchall()
    if not rows:
        raise ApiError(404, "person not found")
    if len(rows) > 1:
        candidates = [
            {
                "person_id": row["id"],
                "display_name": row["display_name"],
                "distinguisher": row["distinguisher"],
                "name_norm": row["name_norm"],
            }
            for row in rows
        ]
        raise ApiError(
            400, "ambiguous person name, use person_id", candidates=candidates
        )
    return rows[0]["id"]


# ---------------------------------------------------------------------------
# HTTP handler
# ---------------------------------------------------------------------------


class RlistRequestHandler(BaseHTTPRequestHandler):
    server_version = "RlistHTTP/1.0"
    protocol_version = "HTTP/1.1"

    # -- response helpers ---------------------------------------------------

    def write_body(self, body):
        if getattr(self, "_head_only", False):
            return
        self.wfile.write(body)

    def send_json(self, payload, status=200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.write_body(body)

    def send_plain(self, status, message):
        body = (message + "\n").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.write_body(body)

    # -- routing ------------------------------------------------------------

    def do_GET(self):  # noqa: N802 (BaseHTTPRequestHandler API)
        parsed = urlparse(self.path)
        path = parsed.path
        params = parse_qs(parsed.query, keep_blank_values=True)

        if path.startswith("/api/"):
            self.handle_api(path, params)
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        elif path in ("/", ""):
            self.serve_static("index.html")
        elif path.startswith("/static/"):
            self.serve_static(unquote(path[len("/static/"):]))
        else:
            self.send_plain(404, "not found")

    def do_HEAD(self):  # noqa: N802
        self._head_only = True
        self.do_GET()

    def handle_api(self, path, params):
        if path == "/api/health":
            self.send_json({"ok": True})
            return

        try:
            conn = connect_db(self.server.db_path)
        except sqlite3.Error as exc:
            logging.exception("cannot open database %s", self.server.db_path)
            self.send_json({"error": f"database unavailable: {exc}"}, 500)
            return

        try:
            self.route_api(conn, path, params)
        except ApiError as exc:
            self.send_json(exc.payload, exc.status)
        except sqlite3.Error as exc:
            logging.exception("database error")
            self.send_json({"error": f"database error: {exc}"}, 500)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:  # pragma: no cover - defensive
            logging.exception("unhandled error")
            try:
                self.send_json({"error": "internal server error"}, 500)
            except OSError:
                pass
        finally:
            conn.close()

    def route_api(self, conn, path, params):
        if path == "/api/stats":
            self.api_stats(conn)
        elif path == "/api/search":
            self.api_search(conn, params)
        elif path == "/api/best":
            self.api_best(conn, params)
        elif path == "/api/timeline":
            self.api_timeline(conn, params)
        elif path == "/api/snapshots":
            self.api_snapshots(conn)
        elif path == "/api/famehall":
            self.api_famehall(conn, params)
        elif path == "/api/history":
            self.api_history(conn, params)
        else:
            raise ApiError(404, "endpoint not found")

    # -- static files -------------------------------------------------------

    def serve_static(self, relative_path):
        if not relative_path or "\x00" in relative_path:
            self.send_plain(404, "not found")
            return

        static_root = os.path.realpath(self.server.static_dir)
        target = os.path.realpath(os.path.join(static_root, relative_path))
        try:
            inside = os.path.commonpath([static_root, target]) == static_root
        except ValueError:
            inside = False
        if not inside or target == static_root or not os.path.isfile(target):
            self.send_plain(404, "not found")
            return

        ext = os.path.splitext(target)[1].lower()
        content_type = CONTENT_TYPES.get(ext)
        if content_type is None:
            guessed, _ = mimetypes.guess_type(target)
            content_type = guessed
        if content_type is None:
            self.send_plain(404, "not found")
            return
        if content_type.startswith("text/") or content_type in (
            "application/json",
            "application/javascript",
            "image/svg+xml",
        ):
            content_type += "; charset=utf-8"

        try:
            with open(target, "rb") as handle:
                body = handle.read()
        except OSError:
            logging.exception("cannot read static file %s", target)
            self.send_plain(500, "cannot read file")
            return

        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.write_body(body)

    # -- API endpoints ------------------------------------------------------

    def api_stats(self, conn):
        snapshots = conn.execute(
            """
            SELECT COUNT(*) AS n,
                   MIN(version) AS first_version,
                   MAX(version) AS last_version,
                   MIN(snapshot_date) AS first_date,
                   MAX(snapshot_date) AS last_date
            FROM snapshots
            """
        ).fetchone()

        def scalar(sql):
            row = conn.execute(sql).fetchone()
            return row[0] if row is not None else None

        latest = latest_snapshot(conn)
        self.send_json(
            {
                "snapshots_count": snapshots["n"],
                "first_version": snapshots["first_version"],
                "last_version": snapshots["last_version"],
                "first_date": snapshots["first_date"],
                "last_date": snapshots["last_date"],
                "persons_count": scalar("SELECT COUNT(*) FROM persons"),
                "rlist_entries_count": scalar(
                    "SELECT COUNT(*) FROM rlist_entries"
                ),
                "famehall_entries_count": scalar(
                    "SELECT COUNT(*) FROM famehall_entries"
                ),
                "nlist_entries_count": scalar(
                    "SELECT COUNT(*) FROM nlist_entries"
                ),
                "history_games_count": scalar(
                    "SELECT COUNT(*) FROM history_games"
                ),
                "history_entries_count": scalar(
                    "SELECT COUNT(*) FROM history_entries"
                ),
                "unique_games_count": scalar(
                    "SELECT COUNT(DISTINCT game_no) FROM history_games"
                ),
                "latest_snapshot": (
                    {
                        "id": latest["id"],
                        "version": latest["version"],
                        "snapshot_date": latest["snapshot_date"],
                    }
                    if latest is not None
                    else None
                ),
            }
        )

    def api_search(self, conn, params):
        query = normalize_query(first_param(params, "q"))
        person_id = int_param(params, "person_id")
        limit = limit_param(params)

        empty = {
            "query": query,
            "persons": [],
            "entries": [],
            "entries_total": 0,
            "famehall_entries": [],
            "famehall_total": 0,
            "nlist_entries": [],
            "nlist_total": 0,
        }
        if not query and person_id is None:
            self.send_json(empty)
            return

        if person_id is not None:
            person_where = "id = ?"
            person_args = (person_id,)
            entry_where = "e.person_id = ?"
            entry_args = (person_id,)
            famehall_where = "f.person_id = ?"
            famehall_args = (person_id,)
            nlist_where = "n.person_id = ?"
            nlist_args = (person_id,)
        else:
            pattern = like_pattern(query)
            person_where = "name_norm LIKE ? ESCAPE '\\'"
            person_args = (pattern,)
            entry_where = "e.name_norm LIKE ? ESCAPE '\\'"
            entry_args = (pattern,)
            famehall_where = "f.name_norm LIKE ? ESCAPE '\\'"
            famehall_args = (pattern,)
            nlist_where = "n.name_norm LIKE ? ESCAPE '\\'"
            nlist_args = (pattern,)

        person_rows = conn.execute(
            PERSON_SEARCH_SQL.format(where=person_where), person_args
        ).fetchall()
        addresses = collect_addresses(conn, f"p.{person_where}", person_args)
        persons = [person_dict(row, addresses) for row in person_rows]

        entries_total = conn.execute(
            f"SELECT COUNT(*) FROM rlist_entries e WHERE {entry_where}",
            entry_args,
        ).fetchone()[0]
        entry_rows = conn.execute(
            f"""
            SELECT e.snapshot_id AS snapshot_id,
                   s.version AS snapshot_version,
                   s.snapshot_date AS snapshot_date,
                   e.rank AS rank,
                   e.person_id AS person_id,
                   e.name AS name,
                   p.distinguisher AS distinguisher,
                   COALESCE(e.address, '') AS address,
                   COALESCE(e.games, 0) AS games,
                   COALESCE(e.rating, 0) AS rating,
                   COALESCE(e.flag, '') AS flag
            FROM rlist_entries e
            JOIN snapshots s ON s.id = e.snapshot_id
            LEFT JOIN persons p ON p.id = e.person_id
            WHERE {entry_where}
            ORDER BY s.snapshot_date ASC, s.version ASC, e.rank ASC
            LIMIT ?
            """,
            entry_args + (limit,),
        ).fetchall()
        entries = [row_to_dict(row) for row in entry_rows]

        famehall_total = conn.execute(
            f"SELECT COUNT(*) FROM famehall_entries f WHERE {famehall_where}",
            famehall_args,
        ).fetchone()[0]
        famehall_rows = conn.execute(
            f"""
            SELECT f.snapshot_id AS snapshot_id,
                   s.version AS snapshot_version,
                   s.snapshot_date AS snapshot_date,
                   f.rank AS rank,
                   f.person_id AS person_id,
                   f.name AS name,
                   p.distinguisher AS distinguisher,
                   COALESCE(f.address, '') AS address,
                   COALESCE(f.games, 0) AS games,
                   COALESCE(f.rating, 0) AS rating,
                   f.last_game AS last_game,
                   f.last_game_year AS last_game_year,
                   f.last_game_month AS last_game_month
            FROM famehall_entries f
            JOIN snapshots s ON s.id = f.snapshot_id
            LEFT JOIN persons p ON p.id = f.person_id
            WHERE {famehall_where}
            ORDER BY s.snapshot_date ASC, f.rank ASC
            LIMIT ?
            """,
            famehall_args + (limit,),
        ).fetchall()
        famehall_entries = [row_to_dict(row) for row in famehall_rows]

        nlist_total = conn.execute(
            f"SELECT COUNT(*) FROM nlist_entries n WHERE {nlist_where}",
            nlist_args,
        ).fetchone()[0]
        nlist_rows = conn.execute(
            f"""
            SELECT n.snapshot_id AS snapshot_id,
                   s.version AS snapshot_version,
                   s.snapshot_date AS snapshot_date,
                   n.rank AS rank,
                   n.person_id AS person_id,
                   n.name AS name,
                   p.distinguisher AS distinguisher,
                   COALESCE(n.address, '') AS address,
                   COALESCE(n.games, 0) AS games,
                   COALESCE(n.rating, 0) AS rating,
                   COALESCE(n.flag, '') AS flag
            FROM nlist_entries n
            JOIN snapshots s ON s.id = n.snapshot_id
            LEFT JOIN persons p ON p.id = n.person_id
            WHERE {nlist_where}
            ORDER BY s.snapshot_date ASC, s.version ASC, n.rank ASC
            LIMIT ?
            """,
            nlist_args + (limit,),
        ).fetchall()
        nlist_entries = [row_to_dict(row) for row in nlist_rows]

        self.send_json(
            {
                "query": query,
                "persons": persons,
                "entries": entries,
                "entries_total": entries_total,
                "famehall_entries": famehall_entries,
                "famehall_total": famehall_total,
                "nlist_entries": nlist_entries,
                "nlist_total": nlist_total,
            }
        )

    def api_best(self, conn, params):
        query = normalize_query(first_param(params, "q"))
        person_id = int_param(params, "person_id")
        limit = limit_param(params)

        if not query and person_id is None:
            self.send_json({"query": query, "matches": [], "match_count": 0})
            return

        if person_id is not None:
            where = "id = ?"
            args = (person_id,)
        else:
            where = "name_norm LIKE ? ESCAPE '\\'"
            args = (like_pattern(query),)

        rows = conn.execute(BEST_SQL.format(where=where), args + (limit,)).fetchall()
        matches = []
        for row in rows:
            item = row_to_dict(row)
            snapshot_date = item.get("best_snapshot_date") or ""
            item["best_year"] = (
                int(snapshot_date[:4]) if len(snapshot_date) >= 4 else None
            )
            matches.append(item)

        self.send_json(
            {"query": query, "matches": matches, "match_count": len(matches)}
        )

    def api_timeline(self, conn, params):
        person_id = resolve_person_id(conn, params)
        person = fetch_person_profile(conn, person_id)
        if person is None:
            raise ApiError(404, "person not found")

        famehall_last_row = conn.execute(
            """
            SELECT f.last_game AS last_game,
                   f.rating AS rating,
                   f.games AS games,
                   s.version AS snapshot_version,
                   s.snapshot_date AS snapshot_date
            FROM famehall_entries f
            JOIN snapshots s ON s.id = f.snapshot_id
            WHERE f.person_id = ?
            ORDER BY s.version DESC, f.rank ASC
            LIMIT 1
            """,
            (person_id,),
        ).fetchone()
        person["famehall_last"] = (
            row_to_dict(famehall_last_row) if famehall_last_row else None
        )

        series_rows = conn.execute(
            """
            SELECT e.snapshot_id AS snapshot_id,
                   s.version AS version,
                   s.snapshot_date AS snapshot_date,
                   e.rank AS rank,
                   COALESCE(e.address, '') AS address,
                   COALESCE(e.games, 0) AS games,
                   COALESCE(e.rating, 0) AS rating,
                   COALESCE(e.flag, '') AS flag
            FROM rlist_entries e
            JOIN snapshots s ON s.id = e.snapshot_id
            WHERE e.person_id = ?
            ORDER BY s.snapshot_date ASC, s.version ASC
            """,
            (person_id,),
        ).fetchall()
        series = [row_to_dict(row) for row in series_rows]

        top3 = []
        latest = latest_snapshot(conn)
        if latest is not None:
            top_rows = conn.execute(
                """
                SELECT e.person_id AS person_id,
                       e.name AS name,
                       e.rank AS rank,
                       COALESCE(e.rating, 0) AS rating,
                       COALESCE(e.address, '') AS address,
                       p.display_name AS display_name,
                       p.distinguisher AS distinguisher
                FROM rlist_entries e
                LEFT JOIN persons p ON p.id = e.person_id
                WHERE e.snapshot_id = ?
                ORDER BY e.rank ASC
                LIMIT 3
                """,
                (latest["id"],),
            ).fetchall()

            person_ids = [
                row["person_id"]
                for row in top_rows
                if row["person_id"] is not None
            ]
            series_map = {}
            if person_ids:
                placeholders = ",".join("?" for _ in person_ids)
                for row in conn.execute(
                    f"""
                    SELECT e.person_id AS person_id,
                           s.version AS version,
                           s.snapshot_date AS snapshot_date,
                           e.rank AS rank,
                           COALESCE(e.rating, 0) AS rating
                    FROM rlist_entries e
                    JOIN snapshots s ON s.id = e.snapshot_id
                    WHERE e.person_id IN ({placeholders})
                    ORDER BY s.snapshot_date ASC, s.version ASC
                    """,
                    person_ids,
                ):
                    series_map.setdefault(row["person_id"], []).append(
                        {
                            "version": row["version"],
                            "snapshot_date": row["snapshot_date"],
                            "rank": row["rank"],
                            "rating": row["rating"],
                        }
                    )

            for row in top_rows:
                top3.append(
                    {
                        "person_id": row["person_id"],
                        "display_name": row["display_name"] or row["name"],
                        "distinguisher": row["distinguisher"],
                        "final_rank": row["rank"],
                        "final_rating": row["rating"],
                        "final_snapshot_version": latest["version"],
                        "address": row["address"],
                        "series": series_map.get(row["person_id"], []),
                    }
                )

        snapshots = [
            {"version": row["version"], "snapshot_date": row["snapshot_date"]}
            for row in conn.execute(
                "SELECT version, snapshot_date FROM snapshots ORDER BY version ASC"
            )
        ]

        self.send_json(
            {
                "person": person,
                "series": series,
                "top3": top3,
                "snapshots": snapshots,
            }
        )

    def api_snapshots(self, conn):
        rows = conn.execute(
            """
            SELECT id, version, snapshot_date, archive_ts, source_archive,
                   date_note, rlist_count, famehall_count, nlist_count,
                   history_games_count
            FROM snapshots
            ORDER BY version ASC
            """
        ).fetchall()
        self.send_json({"snapshots": [row_to_dict(row) for row in rows]})

    def api_famehall(self, conn, params):
        version = int_param(params, "version")
        query = normalize_query(first_param(params, "q"))

        snapshot = snapshot_by_version(conn, version)
        if snapshot is None:
            raise ApiError(404, "snapshot not found")

        where = "f.snapshot_id = ?"
        args = [snapshot["id"]]
        if query:
            where += " AND f.name_norm LIKE ? ESCAPE '\\'"
            args.append(like_pattern(query))

        rows = conn.execute(
            f"""
            SELECT f.rank AS rank,
                   f.person_id AS person_id,
                   f.name AS name,
                   p.distinguisher AS distinguisher,
                   COALESCE(f.address, '') AS address,
                   COALESCE(f.games, 0) AS games,
                   COALESCE(f.rating, 0) AS rating,
                   f.last_game AS last_game,
                   f.last_game_year AS last_game_year,
                   f.last_game_month AS last_game_month
            FROM famehall_entries f
            LEFT JOIN persons p ON p.id = f.person_id
            WHERE {where}
            ORDER BY f.rank ASC
            """,
            args,
        ).fetchall()
        entries = [row_to_dict(row) for row in rows]

        total = conn.execute(
            "SELECT COUNT(*) FROM famehall_entries WHERE snapshot_id = ?",
            (snapshot["id"],),
        ).fetchone()[0]
        has_last_game_dates = bool(
            conn.execute(
                """
                SELECT EXISTS(
                    SELECT 1 FROM famehall_entries
                    WHERE snapshot_id = ?
                      AND last_game IS NOT NULL AND last_game <> ''
                )
                """,
                (snapshot["id"],),
            ).fetchone()[0]
        )

        self.send_json(
            {
                "snapshot": {
                    "id": snapshot["id"],
                    "version": snapshot["version"],
                    "snapshot_date": snapshot["snapshot_date"],
                    "rlist_count": snapshot["rlist_count"],
                    "famehall_count": snapshot["famehall_count"],
                    "history_games_count": snapshot["history_games_count"],
                    "source_archive": snapshot["source_archive"],
                },
                "entries": entries,
                "count": len(entries),
                "total": total,
                "has_last_game_dates": has_last_game_dates,
            }
        )

    def api_history(self, conn, params):
        version = int_param(params, "version")
        game_no = int_param(params, "game_no")

        snapshot = snapshot_by_version(conn, version)
        if snapshot is None:
            raise ApiError(404, "snapshot not found")

        game_rows = conn.execute(
            """
            SELECT g.game_no AS game_no,
                   g.game_master AS game_master,
                   g.game_id AS game_id,
                   g.finished_date AS finished_date,
                   g.finished_date_iso AS finished_date_iso,
                   g.avg_rating AS avg_rating,
                   (SELECT COUNT(*) FROM history_entries he
                     WHERE he.snapshot_id = g.snapshot_id
                       AND he.game_no = g.game_no) AS players_count
            FROM history_games g
            WHERE g.snapshot_id = ?
            ORDER BY g.game_no ASC
            """,
            (snapshot["id"],),
        ).fetchall()

        game = None
        if game_no is not None:
            game_row = conn.execute(
                """
                SELECT game_no, game_master, game_id, finished_date,
                       finished_date_iso, avg_rating
                FROM history_games
                WHERE snapshot_id = ? AND game_no = ?
                """,
                (snapshot["id"], game_no),
            ).fetchone()
            if game_row is None:
                raise ApiError(404, "game not found")
            players = conn.execute(
                """
                SELECT player_order, player_name, name_norm, person_id,
                       old_rating, game_rating, new_rating
                FROM history_entries
                WHERE snapshot_id = ? AND game_no = ?
                ORDER BY player_order ASC
                """,
                (snapshot["id"], game_no),
            ).fetchall()
            game = {
                "game_no": game_row["game_no"],
                "game_master": game_row["game_master"],
                "game_id": game_row["game_id"],
                "finished_date": game_row["finished_date"],
                "finished_date_iso": game_row["finished_date_iso"],
                "avg_rating": game_row["avg_rating"],
                "players": [row_to_dict(row) for row in players],
            }

        self.send_json(
            {
                "snapshot": {
                    "id": snapshot["id"],
                    "version": snapshot["version"],
                    "snapshot_date": snapshot["snapshot_date"],
                    "history_games_count": snapshot["history_games_count"],
                    "rlist_count": snapshot["rlist_count"],
                    "famehall_count": snapshot["famehall_count"],
                    "source_archive": snapshot["source_archive"],
                },
                "games": [row_to_dict(row) for row in game_rows],
                "game": game,
            }
        )

    # -- logging ------------------------------------------------------------

    def log_message(self, fmt, *args):  # noqa: A003
        logging.info("%s - %s", self.address_string(), fmt % args)


class RlistHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, handler, db_path, static_dir):
        super().__init__(address, handler)
        self.db_path = db_path
        self.static_dir = static_dir


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Serve the VGAP R-LIST archive as a web UI + JSON API."
    )
    parser.add_argument("--host", default=DEFAULT_HOST, help="bind address")
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT, help="TCP port"
    )
    parser.add_argument(
        "--db", default=DEFAULT_DB, help="path to rlist.db"
    )
    parser.add_argument(
        "--static", default=DEFAULT_STATIC, help="directory with static files"
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    db_path = os.path.abspath(os.path.expanduser(args.db))
    static_dir = os.path.abspath(os.path.expanduser(args.static))
    if not os.path.isfile(db_path):
        logging.warning("database not found yet: %s", db_path)
    if not os.path.isdir(static_dir):
        logging.warning("static directory not found: %s", static_dir)

    httpd = RlistHTTPServer(
        (args.host, args.port), RlistRequestHandler, db_path, static_dir
    )
    logging.info(
        "serving on http://%s:%d (db=%s, static=%s)",
        args.host,
        args.port,
        db_path,
        static_dir,
    )
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logging.info("shutting down")
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
