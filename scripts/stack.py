"""Languages, frameworks and activity stats measured from Greg's GitHub history.

Usage: python3 scripts/stack.py [--pull]
--pull refreshes the .cache files below with gh. Without it, prints the aggregate computed from the cache.
refresh.py imports pull() and stack_data(). Output holds only names and counts, never repo or file names.
"""
import argparse
import base64
import json
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache"
PR_FILES = CACHE / "pr-files.jsonl"
MANIFESTS = CACHE / "repo-manifests.json"
OWNED = CACHE / "owned-repos.json"
PROFILE = CACHE / "profile.json"
PRS = CACHE / "prs.jsonl"
CALENDAR_START = "2023-11-01"
MONTHLY_LANGUAGES = ["Java", "TypeScript", "Python", "SQL", "Terraform", "Shell"]
AUTHOR = "greguezono"
HISTORY_START = "2018-01"

QUERY = """
query($q:String!,$endCursor:String){search(query:$q,type:ISSUE,first:25,after:$endCursor){
pageInfo{hasNextPage endCursor}
nodes{... on PullRequest{createdAt repository{nameWithOwner} files(first:100){nodes{path additions deletions}}}}}}
"""
JQ = '.data.search.nodes[]|{createdAt,repo:.repository.nameWithOwner,files:[.files.nodes[]?|[.path,.additions,.deletions]]}'

MANIFEST_FILES = ["build.gradle", "build.gradle.kts", "pom.xml", "package.json", "pyproject.toml",
                  "requirements.txt", "Package.swift", "dbt_project.yml", "go.mod", "Cargo.toml"]

EXT = {
    ".java": "Java", ".kt": "Kotlin", ".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript",
    ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".sql": "SQL", ".go": "Go", ".swift": "Swift", ".sol": "Solidity", ".c": "C", ".h": "C",
    ".rs": "Rust", ".rb": "Ruby", ".sh": "Shell", ".bash": "Shell", ".zsh": "Shell",
    ".tf": "Terraform", ".html": "HTML", ".css": "CSS", ".scss": "CSS", ".lua": "Lua",
}

# (framework, manifest substring) checked against each repo's root manifests.
FRAMEWORK_MARKERS = [
    ("Spring Boot", "spring-boot"), ("Gradle", "gradle"), ("JUnit", "junit"), ("Mockito", "mockito"),
    ("jOOQ", "jooq"), ("Flyway", "flyway"), ("Temporal", "temporal"),
    ("React", '"react"'), ("React Native", "react-native"), ("Next.js", '"next"'), ("Expo", '"expo"'),
    ("Node.js", '"@types/node"'), ("Vite", '"vite"'), ("Vitest", '"vitest"'), ("Jest", '"jest"'),
    ("FastAPI", "fastapi"), ("Pydantic", "pydantic"), ("pytest", "pytest"), ("Pandas", "pandas"),
    ("scikit-learn", "scikit-learn"), ("XGBoost", "xgboost"), ("Dagster", "dagster"),
    ("LangChain", "langchain"), ("Anthropic SDK", "anthropic"), ("OpenAI SDK", "openai"),
    ("MCP", "modelcontextprotocol"), ("Modal", "modal"), ("dbt", "dbt"),
    ("SwiftUI", "swift-tools-version"), ("AWS SDK", "awssdk"), ("AWS SDK", "boto3"), ("AWS SDK", "@aws-sdk"),
    ("Snowflake", "snowflake"), ("MySQL", "mysql"), ("Redis", "redis"), ("DynamoDB", "dynamodb"), ("SQS", "sqs"),
    ("Testcontainers", "testcontainers"), ("OpenAPI", "openapi"), ("Lombok", "lombok"), ("Pact", "pact"),
    ("Resilience4j", "resilience4j"), ("Datadog", "datadog"), ("LaunchDarkly", "launchdarkly"), ("Tailwind", "tailwind"),
]
# Frameworks visible from file paths alone.
PATH_MARKERS = [
    ("Docker", lambda p: p.rsplit("/", 1)[-1].startswith("Dockerfile")),
    ("GitHub Actions", lambda p: p.startswith(".github/workflows/")),
    ("Kubernetes / Helm", lambda p: "/helm/" in f"/{p}" or "chart.yaml" in p.lower() or "/k8s/" in f"/{p}"),
    ("Terraform", lambda p: p.endswith(".tf")),
    ("Flyway", lambda p: "/db/migration/" in p),
    ("React", lambda p: p.endswith((".tsx", ".jsx"))),
    ("SwiftUI", lambda p: p.endswith(".swift")),
    ("dbt", lambda p: p.startswith("models/") and p.endswith(".sql")),
]


def gh(args, retries=4):
    error = ""
    for attempt in range(retries):
        result = subprocess.run(["gh", *args], capture_output=True, text=True)
        if result.returncode == 0:
            return result.stdout
        error = result.stderr.strip()[:300]
        if "404" in error or "Not Found" in error:
            return None
        time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"gh {' '.join(args[:3])} failed: {error}")


def months(lo, hi):
    y, m = map(int, lo.split("-"))
    while f"{y:04d}-{m:02d}" <= hi:
        yield f"{y:04d}-{m:02d}"
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def pull_pr_files(series_end):
    """Re-pull the last cached month onward; earlier months are immutable enough to keep."""
    import datetime as dt
    cached = [json.loads(line) for line in PR_FILES.read_text().splitlines() if line.strip()] if PR_FILES.exists() else []
    start = max((r["createdAt"][:7] for r in cached), default=HISTORY_START)
    rows = [r for r in cached if r["createdAt"][:7] < start]
    for month in months(start, series_end):
        first = dt.date.fromisoformat(month + "-01")
        last = (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
        out = gh(["api", "graphql", "--paginate", "-f", f"q=author:{AUTHOR} type:pr created:{first}..{last}",
                  "-f", f"query={QUERY}", "--jq", JQ])
        rows += [json.loads(line) for line in (out or "").splitlines() if line.strip()]
    CACHE.mkdir(exist_ok=True)
    PR_FILES.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    print(f"pulled files for {len(rows)} PRs", file=sys.stderr)
    return rows


def pull_manifests(repos):
    manifests = {}
    for repo in sorted(repos):
        texts = []
        for name in MANIFEST_FILES:
            raw = gh(["api", f"repos/{repo}/contents/{name}", "--jq", ".content"], retries=2)
            if raw and raw.strip():
                texts.append(base64.b64decode(raw.strip()).decode("utf-8", "ignore").lower())
        manifests[repo] = "\n".join(texts)
    MANIFESTS.write_text(json.dumps(manifests))
    print(f"read manifests for {len(manifests)} repos", file=sys.stderr)


def pull_owned():
    out = gh(["repo", "list", AUTHOR, "--limit", "200", "--json", "nameWithOwner,isFork,createdAt,languages"])
    OWNED.write_text(out or "[]")


def pull_profile(series_end):
    """Daily contribution calendar since CALENDAR_START, plus how many teammates' PRs Greg reviewed."""
    days = {}
    for year in range(int(CALENDAR_START[:4]), int(series_end[:4]) + 1):
        query = (f'{{user(login:"{AUTHOR}"){{contributionsCollection(from:"{year}-01-01T00:00:00Z",'
                 f'to:"{year}-12-31T23:59:59Z"){{contributionCalendar{{weeks{{contributionDays{{date contributionCount}}}}}}}}}}}}')
        out = gh(["api", "graphql", "-f", f"query={query}", "--jq",
                  ".data.user.contributionsCollection.contributionCalendar.weeks[].contributionDays[]|[.date,.contributionCount]"])
        days.update({d: n for d, n in map(json.loads, (out or "").splitlines())})
    reviewed = gh(["api", "graphql", "-f",
                   f'query={{search(query:"reviewed-by:{AUTHOR} -author:{AUTHOR} type:pr",type:ISSUE,first:1){{issueCount}}}}',
                   "--jq", ".data.search.issueCount"])
    PROFILE.write_text(json.dumps({"days": days, "reviewed": int(reviewed or 0)}))


def pull(series_end):
    rows = pull_pr_files(series_end)
    pull_manifests({r["repo"] for r in rows})
    pull_owned()
    pull_profile(series_end)


def language_of(path):
    dot = path.rfind(".")
    return EXT.get(path[dot:].lower()) if dot > path.rfind("/") else None


NOT_LANGUAGES = {"Makefile", "Procfile", "Dockerfile", "HCL", "Jupyter Notebook"}
# Used before this GitHub account existed for work, so there is no activity to measure.
OFF_GITHUB = [{"name": "Solidity", "prs": 0, "repos": 0, "since": "2022", "last": "2023", "lines": 0,
               "tier": "experimented", "note": "Brydge era, not on GitHub"}]


def tier(prs, top, repos):
    if prs >= max(40, top * 0.15):
        return "daily"
    if prs >= 10:
        return "regular"
    return "experimented" if prs or repos else None


def stack_data(series_end):
    rows = [json.loads(line) for line in PR_FILES.read_text().splitlines() if line.strip()]
    rows = [r for r in rows if r["createdAt"][:7] <= series_end]
    manifests = json.loads(MANIFESTS.read_text())
    owned = json.loads(OWNED.read_text())

    lang = defaultdict(lambda: {"prs": 0, "lines": 0, "repos": set(), "first": "9999", "last": "0000"})
    fw = defaultdict(lambda: {"prs": 0, "repos": set(), "first": "9999", "last": "0000"})
    repo_fw = {repo: {f for f, mark in FRAMEWORK_MARKERS if mark in text} for repo, text in manifests.items()}
    repo_fw = {repo: fws - ({"React"} if "React Native" in fws and "react-dom" not in manifests[repo] else set())
               for repo, fws in repo_fw.items()}

    def touch(bucket, key, year, repo):
        b = bucket[key]
        b["prs"] += 1
        b["repos"].add(repo)
        b["first"], b["last"] = min(b["first"], year), max(b["last"], year)

    for r in rows:
        year, seen_lang, seen_fw = r["createdAt"][:4], defaultdict(int), set(repo_fw.get(r["repo"], ()))
        for path, add, rem in r["files"]:
            if (name := language_of(path)):
                seen_lang[name] += add + rem
            seen_fw |= {f for f, test in PATH_MARKERS if test(path)}
        for name, lines in seen_lang.items():
            touch(lang, name, year, r["repo"])
            lang[name]["lines"] += lines
        for name in seen_fw:
            touch(fw, name, year, r["repo"])

    # Personal and school repos without PRs count as one experiment each. Languages under 10% of a
    # repo's bytes are usually vendored or build files, so they are skipped.
    for repo in owned:
        if repo["isFork"]:
            continue
        nodes = repo.get("languages") or []
        total = sum(n["size"] for n in nodes) or 1
        for node in nodes:
            name = {"SCSS": "CSS"}.get(node["node"]["name"], node["node"]["name"])
            if node["size"] / total < 0.1 or name in NOT_LANGUAGES:
                continue
            if repo["nameWithOwner"] not in lang[name]["repos"]:
                lang[name]["repos"].add(repo["nameWithOwner"])
                y = repo["createdAt"][:4]
                lang[name]["first"], lang[name]["last"] = min(lang[name]["first"], y), max(lang[name]["last"], y)

    def finish(bucket):
        top = max((v["prs"] for v in bucket.values()), default=1)
        out = [{"name": k, "prs": v["prs"], "repos": len(v["repos"]), "since": v["first"], "last": v["last"],
                **({"lines": v["lines"]} if "lines" in v else {}), "tier": tier(v["prs"], top, len(v["repos"]))}
               for k, v in bucket.items()]
        return sorted(out, key=lambda d: (-d["prs"], -d["repos"], d["name"]))

    languages = finish(lang) + OFF_GITHUB
    frameworks = finish(fw)
    return {"languages": languages, "frameworks": frameworks,
            "languageCount": len(languages), "frameworkCount": len(frameworks),
            "monthly": monthly_languages(rows, series_end), "profile": profile_stats(rows, series_end)}


def monthly_languages(rows, series_end):
    span = list(months(CALENDAR_START[:7], series_end))
    series = {name: [0] * len(span) for name in MONTHLY_LANGUAGES + ["Other"]}
    index = {m: i for i, m in enumerate(span)}
    for r in rows:
        if (i := index.get(r["createdAt"][:7])) is None:
            continue
        for name in {language_of(p) for p, _, _ in r["files"]} - {None}:
            series[name if name in series else "Other"][i] += 1
    return {"months": span, "series": series}


def is_test(path):
    return "test" in path.lower()


def profile_stats(rows, series_end):
    import datetime as dt
    import statistics as st
    prs = [p for p in map(json.loads, PRS.read_text().splitlines()) if p["createdAt"][:7] <= series_end]
    merged = [p for p in prs if p["mergedAt"]]
    hours = [(dt.datetime.fromisoformat(p["mergedAt"][:-1]) - dt.datetime.fromisoformat(p["createdAt"][:-1]))
             .total_seconds() / 3600 for p in merged]
    lines = [(is_test(f), a + d) for r in rows for f, a, d in r["files"]]
    profile = json.loads(PROFILE.read_text())
    days = {d: n for d, n in profile["days"].items() if CALENDAR_START <= d and d[:7] <= series_end}
    streak = best = 0
    for d in sorted(days):
        streak = streak + 1 if days[d] else 0
        best = max(best, streak)
    weekday = sum(n for d, n in days.items() if dt.date.fromisoformat(d).weekday() < 5)
    busiest = max(days, key=days.get)
    return {
        "prs": len(prs), "merged": len(merged), "commits": sum(p["commits"] for p in prs),
        "additions": sum(p["additions"] for p in prs), "deletions": sum(p["deletions"] for p in prs),
        "medianHoursToMerge": round(st.median(hours), 1), "mergedSameDay": sum(h < 24 for h in hours),
        "testLineShare": round(sum(n for t, n in lines if t) / max(1, sum(n for _, n in lines)), 2),
        "prsWithTests": round(sum(any(is_test(f) for f, _, _ in r["files"]) for r in rows) / max(1, len(rows)), 2),
        "reviewed": profile["reviewed"], "contributions": sum(days.values()),
        "activeDays": sum(1 for n in days.values() if n), "longestStreak": best,
        "busiestDay": days[busiest], "weekdayShare": round(weekday / max(1, sum(days.values())), 2),
        "days": days,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pull", action="store_true")
    parser.add_argument("--series-end", default="2026-10")
    args = parser.parse_args()
    if args.pull:
        pull(args.series_end)
    data = stack_data(args.series_end)
    data["profile"].pop("days")
    print(json.dumps(data, indent=1))


if __name__ == "__main__":
    main()
