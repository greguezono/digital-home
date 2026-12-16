"""Pull greguezono's GitHub activity into the local database, rebuild index.html from it, and optionally publish.

Usage: python3 scripts/refresh.py [--skip-pull] [--publish] [--if-stale]
launchd runs --publish --if-stale at login and every 6 hours. Once the latest complete month is live,
it only checks the current month for the separate month-to-date card. The main series ends at the last complete month.
The pull re-fetches only months from the oldest open PR or the last REPULL_MONTHS pulled months onward (--full: all),
with a timeout per gh call.
The pull goes to ~/code/local-crons/db/digital-home.db (see db.py); the page is built only from that database.
--publish builds from origin/main's template.html in a temporary worktree and pushes only index.html and cards/
(profile README cards), so local branches and uncommitted edits neither ship nor block it.
"""
import argparse
import datetime as dt
import json
import signal
import statistics as st
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import db
import stack

ROOT = Path(__file__).resolve().parent.parent
AUTHOR = "greguezono"
HISTORY_START = "2018-01"
SERIES_START = "2023-11"
FIRST_AI_DATE = "2025-12-05"
BASELINE = ("2024-12", "2025-11")
PRE = ("2023-11", "2025-11")
BIGGER = ("2025-12", "2026-03")
MORE_START = "2026-04"
QUERY = """
query($q:String!,$endCursor:String){search(query:$q,type:ISSUE,first:50,after:$endCursor){
pageInfo{hasNextPage endCursor}
nodes{... on PullRequest{createdAt mergedAt state additions deletions changedFiles commits{totalCount} repository{nameWithOwner} body}}}}
"""
JQ = (
    '.data.search.nodes[]|{createdAt,mergedAt,state,additions,deletions,changedFiles,'
    'commits:.commits.totalCount,repo:.repository.nameWithOwner,'
    'claude:((.body//"")|test("Claude|claude.ai|Codex|codex";""))}'
)


def months(lo, hi):
    y, m = map(int, lo.split("-"))
    out = []
    while f"{y:04d}-{m:02d}" <= hi:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def last_complete_month(today):
    return (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")


def month_bounds(month):
    first = dt.date.fromisoformat(month + "-01")
    nxt = (first + dt.timedelta(days=32)).replace(day=1)
    return first.isoformat(), (nxt - dt.timedelta(days=1)).isoformat()


def pull_month(month):
    lo, hi = month_bounds(month)
    out = stack.gh(["api", "graphql", "--paginate", "-f", f"q=author:{AUTHOR} type:pr created:{lo}..{hi}",
                    "-f", f"query={QUERY}", "--jq", JQ], label=f"prs {month}")
    if out is None:
        raise RuntimeError(f"gh search returned 404 for {month}")
    return parse_jsonl(out, f"gh output for {month}")


def pull_month_to_date(today):
    prs = pull_month(today.strftime("%Y-%m"))
    return {
        "asOf": today.isoformat(),
        "prs": len(prs),
        "merged": sum(bool(p["mergedAt"]) for p in prs),
        "commits": sum(p["commits"] for p in prs),
        "repos": len({p["repo"] for p in prs}),
    }


REPULL_MONTHS = 3   # trailing months re-pulled every run, for late merges, reopened PRs and edited PR bodies


def prs_start_month(full=False):
    """First month to re-pull: the oldest still-open PR, or REPULL_MONTHS before the last pulled month.
    Earlier months keep their stored rows; --full re-pulls everything."""
    stored, through = db.load_prs(), db.pulled_through()
    if full or not stored or not through:
        return HISTORY_START
    open_months = [p["createdAt"][:7] for p in stored if p["state"] == "OPEN"]
    y, m = map(int, through.split("-"))
    m -= REPULL_MONTHS - 1
    while m < 1:
        y, m = y - 1, m + 12
    return min(open_months + [f"{y:04d}-{m:02d}"])


def parse_jsonl(text, source):
    try:
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON in {source}: {exc}") from exc


def pull(series_end, full=False):
    run = db.start_run(series_end)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("killed by SIGTERM"))
    try:
        start = prs_start_month(full)
        fresh = []
        for month in months(start, series_end):
            fresh += pull_month(month)
            print(f"  prs {month}: {len(fresh)} so far", file=sys.stderr, flush=True)
        prs = [p for p in db.load_prs() if p["createdAt"][:7] < start] + fresh
        if not prs:
            raise RuntimeError("GitHub returned no PRs; keeping the existing database")
        db.save_snapshot(series_end, fresh, prs_from_month=start, **stack.pull(series_end, prs, start, full))
    except BaseException as exc:
        db.finish_run(run, "failed", str(exc))
        raise
    db.finish_run(run, "ok", f"{len(prs)} PRs")
    print(f"pulled {len(prs)} PRs through {series_end} into {db.DB}")


def summarize(prs, month_count):
    merged = [p for p in prs if p["mergedAt"]]
    return {
        "prs": len(prs),
        "prsPerMonth": round(len(prs) / month_count, 1),
        "mergedPerMonth": round(len(merged) / month_count, 1),
        "mergeRate": round(100 * len(merged) / len(prs)) if prs else 0,
        "medianAdditions": st.median(p["additions"] for p in prs) if prs else 0,
        "medianFiles": st.median(p["changedFiles"] for p in prs) if prs else 0,
        "churnPerMonth": round(sum(p["additions"] + p["deletions"] for p in prs) / month_count),
        "mergedChurnPerMonth": round(sum(p["additions"] + p["deletions"] for p in merged) / month_count),
        "repos": len({p["repo"] for p in prs}),
        "aiMentioned": sum(p["claude"] for p in prs),
    }


def report_data(series_end):
    prs = [p for p in db.load_prs() if p["createdAt"][:7] <= series_end]
    if not prs:
        raise RuntimeError(f"{db.DB} has no PRs; run without --skip-pull first")
    by_month = defaultdict(list)
    for p in prs:
        by_month[p["createdAt"][:7]].append(p)

    series = months(SERIES_START, series_end)
    monthly = [{"month": m, **summarize(by_month[m], 1)} for m in series]

    phase_ranges = {
        "baseline": BASELINE,
        "pre": PRE,
        "post": (FIRST_AI_DATE[:7], series_end),
        "bigger": BIGGER,
        "more": (MORE_START, series_end),
    }
    phases = {}
    for name, (lo, hi) in phase_ranges.items():
        span = months(lo, hi)
        phases[name] = {"from": lo, "to": hi, "months": len(span),
                        **summarize([p for m in span for p in by_month[m]], len(span))}

    quarterly = defaultdict(list)
    for m in series:
        y, mm = m.split("-")
        quarterly[f"{y} Q{(int(mm) - 1) // 3 + 1}"].extend(by_month[m])
    quarters = [
        {"quarter": q, "repos": len({p["repo"] for p in v}),
         "mergeRate": round(100 * sum(1 for p in v if p["mergedAt"]) / len(v))}
        for q, v in quarterly.items() if v
    ]

    multiplier = {
        k: round(phases["post"][k] / phases["baseline"][k], 1)
        for k in ("prsPerMonth", "mergedPerMonth", "medianAdditions", "churnPerMonth", "mergedChurnPerMonth")
    }
    data = {
        "firstAiDate": FIRST_AI_DATE,
        "seriesEnd": series_end,
        "pulledAt": db.pulled_at(),
        "totalPrs": len(prs),
        "monthly": monthly,
        "quarters": quarters,
        "phases": phases,
        "multiplier": multiplier,
    }
    return data


def build(series_end, month_to_date, root=ROOT):
    from profile_card import write_cards  # profile_card imports this module
    data = {**report_data(series_end), "stack": stack.stack_data(series_end), "monthToDate": month_to_date}
    write_cards(data, root / "cards")
    template = (root / "template.html").read_text()
    (root / "index.html").write_text(template.replace("/*__DATA__*/null", json.dumps(data)))
    print(json.dumps({"seriesEnd": series_end, "totalPrs": data["totalPrs"], "multiplier": data["multiplier"]}))


def git(*args, cwd=ROOT):
    result = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()[:300]}")
    return result.stdout


def publish(series_end, month_to_date):
    """Build from origin/main's template in a throwaway worktree, commit index.html and cards/, and push.

    Runs beside whatever branch or uncommitted edits the main checkout has, so the job never needs a hand."""
    git("fetch", "origin", "main")
    git("worktree", "prune")
    with tempfile.TemporaryDirectory(prefix="digital-home-publish-") as tmp:
        tree = Path(tmp) / "main"
        git("worktree", "add", "--detach", str(tree), "origin/main")
        try:
            build(series_end, month_to_date, tree)
            git("add", "--", "index.html", "cards", cwd=tree)
            if git("diff", "--cached", "--name-only", cwd=tree).strip():
                git("commit", "-m", f"Refresh data through {series_end}", cwd=tree)
                git("push", "origin", "HEAD:main", cwd=tree)
                print(f"published data through {series_end}")
            else:
                print("index.html and cards unchanged; nothing to publish")
        finally:
            git("worktree", "remove", "--force", str(tree))


def published_data():
    try:
        git("fetch", "origin", "main")
        html = git("show", "origin/main:index.html")
        return json.JSONDecoder().raw_decode(html.split("const DATA = ", 1)[1])[0]
    except (RuntimeError, IndexError, ValueError) as exc:
        print(f"cannot read published index.html: {exc}", file=sys.stderr)
        return {}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--if-stale", action="store_true",
                        help="only publish when completed months or month-to-date data change")
    parser.add_argument("--full", action="store_true", help="re-pull every month since HISTORY_START and every repo manifest")
    parser.add_argument("--skip-pull", action="store_true", help="rebuild from the local database without pulling")
    parser.add_argument("--publish", action="store_true",
                        help="build from origin/main in a temporary worktree and push index.html and cards/")
    args = parser.parse_args()
    today = dt.date.today()
    series_end = last_complete_month(today)
    published = published_data() if args.if_stale else {}
    if args.skip_pull:
        month_to_date = db.month_to_date()
        if month_to_date and month_to_date["asOf"][:7] != today.strftime("%Y-%m"):
            month_to_date = None
    else:
        if args.full or not args.if_stale or db.pulled_through() != series_end:
            pull(series_end, args.full)
        month_to_date = pull_month_to_date(today)
        db.save_month_to_date(month_to_date)
    if not args.full and published.get("seriesEnd") == series_end and published.get("monthToDate") == month_to_date:
        print(f"complete through {series_end}; month-to-date unchanged")
        return
    if args.publish:
        publish(series_end, month_to_date)
    else:
        build(series_end, month_to_date)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"refresh failed: {exc}", file=sys.stderr)
        sys.exit(1)
