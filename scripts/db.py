"""Local SQLite store for everything pulled from GitHub. The page is built only from this database.

Usage: python3 scripts/db.py import-cache   one-time import of the legacy .cache/*.json[l] files
       python3 scripts/db.py status         show row counts and the last pull runs
"""
import argparse
import datetime as dt
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache"
DB = Path.home() / "code" / "local-crons" / "db" / "digital-home.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS prs (
  repo TEXT NOT NULL, created_at TEXT NOT NULL, merged_at TEXT, state TEXT NOT NULL,
  additions INTEGER NOT NULL, deletions INTEGER NOT NULL, changed_files INTEGER NOT NULL,
  commits INTEGER NOT NULL, claude INTEGER NOT NULL,
  PRIMARY KEY (repo, created_at));
CREATE TABLE IF NOT EXISTS pr_files (
  repo TEXT NOT NULL, created_at TEXT NOT NULL, position INTEGER NOT NULL,
  path TEXT NOT NULL, additions INTEGER NOT NULL, deletions INTEGER NOT NULL,
  PRIMARY KEY (repo, created_at, position));
CREATE TABLE IF NOT EXISTS pr_file_pulls (
  repo TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (repo, created_at));
CREATE TABLE IF NOT EXISTS repo_manifests (repo TEXT PRIMARY KEY, text TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS owned_repos (
  name_with_owner TEXT PRIMARY KEY, is_fork INTEGER NOT NULL, created_at TEXT NOT NULL, languages TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS contribution_days (day TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS pull_runs (
  id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, series_end TEXT NOT NULL,
  status TEXT NOT NULL, detail TEXT);
"""


def connect():
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.executescript(SCHEMA)
    return con


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def pulled_through():
    with closing(connect()) as con:
        row = con.execute("SELECT value FROM meta WHERE key = 'pulled_through'").fetchone()
    return row[0] if row else None


def pulled_at():
    """ISO timestamp of the last successful pull, or None before the first pull."""
    with closing(connect()) as con:
        row = con.execute("SELECT value FROM meta WHERE key = 'pulled_at'").fetchone()
    return row[0] if row else None


def month_to_date():
    with closing(connect()) as con:
        row = con.execute("SELECT value FROM meta WHERE key = 'month_to_date'").fetchone()
    return parse_json(row[0], "month_to_date") if row else None


def save_month_to_date(data):
    with closing(connect()) as con, con:
        con.execute("INSERT OR REPLACE INTO meta VALUES ('month_to_date', ?)", (json.dumps(data),))


def start_run(series_end):
    """Record a new pull run; runs still marked 'running' were killed, so mark them abandoned."""
    with closing(connect()) as con, con:
        con.execute("UPDATE pull_runs SET status = 'abandoned', finished_at = ? WHERE status = 'running'", (now(),))
        return con.execute("INSERT INTO pull_runs (started_at, series_end, status) VALUES (?, ?, 'running')",
                           (now(), series_end)).lastrowid


def finish_run(run_id, status, detail=""):
    with closing(connect()) as con, con:
        con.execute("UPDATE pull_runs SET finished_at = ?, status = ?, detail = ? WHERE id = ?",
                    (now(), status, detail[:500], run_id))


def save_snapshot(series_end, prs, pr_files, files_from_month, manifests, owned, profile, prs_from_month="0000-00"):
    """Replace pulled data in one transaction, so a failed pull never leaves a half-written database.
    `prs` holds only PRs created in prs_from_month or later; earlier stored PRs are kept.
    A fresh PR older than prs_from_month would hit the primary key and roll the whole snapshot back."""
    with closing(connect()) as con, con:
        con.execute("DELETE FROM prs WHERE substr(created_at, 1, 7) >= ?", (prs_from_month,))
        con.executemany("INSERT INTO prs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", [
            (p["repo"], p["createdAt"], p["mergedAt"], p["state"], p["additions"], p["deletions"],
             p["changedFiles"], p["commits"], int(p["claude"])) for p in prs])
        if files_from_month is not None:
            con.execute("DELETE FROM pr_files WHERE substr(created_at, 1, 7) >= ?", (files_from_month,))
            con.execute("DELETE FROM pr_file_pulls WHERE substr(created_at, 1, 7) >= ?", (files_from_month,))
            write_files(con, pr_files)
        con.execute("DELETE FROM repo_manifests")
        con.executemany("INSERT INTO repo_manifests VALUES (?, ?)", [(repo, text) for repo, text in sorted(manifests.items())])
        con.execute("DELETE FROM owned_repos")
        con.executemany("INSERT INTO owned_repos VALUES (?, ?, ?, ?)", [
            (r["nameWithOwner"], int(r["isFork"]), r["createdAt"], json.dumps(r.get("languages") or []))
            for r in owned])
        con.executemany("INSERT OR REPLACE INTO contribution_days VALUES (?, ?)",
                        [(day, count) for day, count in sorted(profile["days"].items())])
        con.executemany("INSERT OR REPLACE INTO meta VALUES (?, ?)",
                        [("reviewed", str(profile["reviewed"])), ("pulled_through", series_end), ("pulled_at", now())])


def write_files(con, rows):
    con.executemany("INSERT INTO pr_file_pulls VALUES (?, ?)", [(r["repo"], r["createdAt"]) for r in rows])
    con.executemany("INSERT INTO pr_files VALUES (?, ?, ?, ?, ?, ?)", [
        (r["repo"], r["createdAt"], i, path, add, rem)
        for r in rows for i, (path, add, rem) in enumerate(r["files"])])


def load_prs():
    with closing(connect()) as con:
        rows = con.execute("SELECT repo, created_at, merged_at, state, additions, deletions, changed_files, commits, claude "
                           "FROM prs ORDER BY created_at DESC, repo").fetchall()
    return [{"repo": r[0], "createdAt": r[1], "mergedAt": r[2], "state": r[3], "additions": r[4], "deletions": r[5],
             "changedFiles": r[6], "commits": r[7], "claude": bool(r[8])} for r in rows]


def load_pr_files():
    with closing(connect()) as con:
        pulled = con.execute("SELECT repo, created_at FROM pr_file_pulls ORDER BY created_at DESC, repo").fetchall()
        files = con.execute("SELECT repo, created_at, path, additions, deletions FROM pr_files "
                            "ORDER BY repo, created_at, position").fetchall()
    by_pr = {key: [] for key in pulled}
    for repo, created, path, add, rem in files:
        by_pr[(repo, created)].append([path, add, rem])
    return [{"repo": repo, "createdAt": created, "files": by_pr[(repo, created)]} for repo, created in pulled]


def load_manifests():
    with closing(connect()) as con:
        return dict(con.execute("SELECT repo, text FROM repo_manifests ORDER BY repo"))


def load_owned():
    with closing(connect()) as con:
        rows = con.execute("SELECT name_with_owner, is_fork, created_at, languages FROM owned_repos "
                           "ORDER BY name_with_owner").fetchall()
    return [{"nameWithOwner": r[0], "isFork": bool(r[1]), "createdAt": r[2], "languages": parse_json(r[3], r[0])}
            for r in rows]


def parse_json(text, source):
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON in {source}: {exc}") from exc


def read_json(name):
    try:
        text = (CACHE / name).read_text()
    except OSError as exc:
        raise RuntimeError(f"cannot read {CACHE / name}: {exc}") from exc
    if name.endswith(".jsonl"):
        return [parse_json(line, name) for line in text.splitlines() if line.strip()]
    return parse_json(text, name)


def load_profile():
    with closing(connect()) as con:
        days = dict(con.execute("SELECT day, count FROM contribution_days ORDER BY day"))
        reviewed = con.execute("SELECT value FROM meta WHERE key = 'reviewed'").fetchone()
    return {"days": days, "reviewed": int(reviewed[0]) if reviewed else 0}


def import_cache(series_end):
    save_snapshot(series_end, read_json("prs.jsonl"), read_json("pr-files.jsonl"), "0000-00",
                  read_json("repo-manifests.json"), read_json("owned-repos.json"), read_json("profile.json"))


def status():
    with closing(connect()) as con:
        counts = con.execute(
            "SELECT (SELECT count(*) FROM prs), (SELECT count(*) FROM pr_file_pulls), (SELECT count(*) FROM pr_files), "
            "(SELECT count(*) FROM repo_manifests), (SELECT count(*) FROM owned_repos), "
            "(SELECT count(*) FROM contribution_days)").fetchone()
        names = ("prs", "pr_file_pulls", "pr_files", "repo_manifests", "owned_repos", "contribution_days")
        for i, name in enumerate(names):
            print(f"{name:18} {counts[i]}")
        for key, value in con.execute("SELECT key, value FROM meta ORDER BY key"):
            print(f"{key:18} {value}")
        for row in con.execute("SELECT started_at, series_end, status, detail FROM pull_runs ORDER BY id DESC LIMIT 5"):
            print("run", *row)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["import-cache", "status"])
    parser.add_argument("--series-end", help="month the legacy cache covers, e.g. 2026-10")
    args = parser.parse_args()
    if args.command == "import-cache":
        if not args.series_end:
            sys.exit("--series-end is required for import-cache")
        import_cache(args.series_end)
    status()


if __name__ == "__main__":
    main()
