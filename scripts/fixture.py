"""Build a synthetic index.html with N extra months, to test that the charts survive growth.

Usage: python3 scripts/fixture.py --extend N --out .fixtures/n6.html
Reads the local database (read-only), repeats the last 12 real months N more times (monthly series, quarters, heatmap
days, language series), moves seriesEnd and pulledAt forward, and writes the page. Never writes the database.
"""
import argparse
import calendar
import copy
import datetime as dt
import json
from pathlib import Path

import refresh
import stack

ROOT = refresh.ROOT


def add_months(month, n):
    y, m = map(int, month.split("-"))
    k = y * 12 + (m - 1) + n
    return f"{k // 12:04d}-{k % 12 + 1:02d}"


def quarter_of(month):
    return f"{month[:4]} Q{(int(month[5:]) - 1) // 3 + 1}"


def extend(data, n):
    """Return a copy of `data` (report_data + stack) with n synthetic months appended."""
    d = copy.deepcopy(data)
    if n <= 0:
        return d
    real_end = d["seriesEnd"]
    monthly = d["monthly"]
    template = monthly[-12:]
    for k in range(n):
        month = add_months(real_end, k + 1)
        monthly.append({**template[k % 12], "month": month})
    new_end = add_months(real_end, n)
    d["seriesEnd"] = new_end
    d["pulledAt"] = add_months(new_end, 1) + "-04T09:00:00"

    # quarters: a new quarter copies the quarter four quarters (one year) earlier
    by_q = {q["quarter"]: q for q in d["quarters"]}
    for k in range(n):
        q = quarter_of(add_months(real_end, k + 1))
        if q not in by_q:
            src = by_q[f"{int(q[:4]) - 1}{q[4:]}"]
            by_q[q] = {**src, "quarter": q}
            d["quarters"].append(by_q[q])
    d["quarters"].sort(key=lambda q: q["quarter"])

    # open-ended phases keep ending at the series end
    for p in d["phases"].values():
        if p["to"] == real_end:
            p["to"] = new_end
            p["months"] = len(refresh.months(p["from"], new_end))
    d["totalPrs"] += sum(m["prs"] for m in monthly[-n:])

    st = d["stack"]["monthly"]
    last12 = list(range(len(st["months"]) - 12, len(st["months"])))
    for k in range(n):
        st["months"].append(add_months(real_end, k + 1))
        for series in st["series"].values():
            series.append(series[last12[k % 12]])

    days = d["stack"]["profile"]["days"]
    src_days = dict(days)
    for k in range(n):
        month = add_months(real_end, k + 1)
        src = add_months(real_end, -11 + k % 12)
        for day in range(1, calendar.monthrange(int(month[:4]), int(month[5:]))[1] + 1):
            value = src_days.get(f"{src}-{day:02d}")
            if value is not None:
                days[f"{month}-{day:02d}"] = value
    return d


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extend", type=int, default=0, help="number of synthetic months to append")
    parser.add_argument("--out", type=Path, required=True, help="output html file (e.g. .fixtures/n6.html)")
    args = parser.parse_args()
    series_end = refresh.last_complete_month(dt.date.today())
    data = {**refresh.report_data(series_end), "stack": stack.stack_data(series_end)}
    data = extend(data, args.extend)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    template = (ROOT / "template.html").read_text()
    args.out.write_text(template.replace("/*__DATA__*/null", json.dumps(data)))
    print(f"{args.out}: seriesEnd {data['seriesEnd']}, {len(data['monthly'])} months")


if __name__ == "__main__":
    main()
