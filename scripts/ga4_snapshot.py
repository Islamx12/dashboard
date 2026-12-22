#!/usr/bin/env python3
"""Snapshot the games site's Google Analytics 4 numbers into site.json.

Reads the service account key from the GA4_SA_KEY environment variable (a
GitHub Actions secret) and writes a small JSON file the dashboard reads.
"""

import json
import os
import re
import sys
import traceback
from datetime import datetime, timezone

PROPERTY = "properties/571264668"  # «لعبتنا — ألعاب عربية» (Islam's GA4 property)
GAME_PATH = re.compile(r"^/games/[^/]+/$")
# Site pages that live under /games/ but are not games themselves.
GAME_EXCLUDE = {
    "/games/leaderboard/",
    "/games/all/",
    "/games/articles/",
    "/games/about/",
    "/games/privacy/",
    "/games/contact/",
}


def make_client():
    from google.analytics.data_v1beta import BetaAnalyticsDataClient

    raw = os.environ.get("GA4_SA_KEY", "").strip()
    if not raw:
        raise SystemExit("GA4_SA_KEY is empty - the repository secret is missing")
    try:
        info = json.loads(raw)
    except ValueError as exc:
        raise SystemExit("GA4_SA_KEY is not valid JSON: %s" % exc)
    return BetaAnalyticsDataClient.from_service_account_info(info)


def run(client, dims, mets, days, limit=50, order_metric=None, order_dim=None):
    from google.analytics.data_v1beta.types import (
        DateRange,
        Dimension,
        Metric,
        OrderBy,
        RunReportRequest,
    )

    req = RunReportRequest(
        property=PROPERTY,
        date_ranges=[DateRange(start_date="%ddaysAgo" % (days - 1), end_date="today")],
        dimensions=[Dimension(name=d) for d in dims],
        metrics=[Metric(name=m) for m in mets],
        limit=limit,
    )
    if order_metric:
        req.order_bys = [
            OrderBy(metric=OrderBy.MetricOrderBy(metric_name=order_metric), desc=True)
        ]
    elif order_dim:
        req.order_bys = [
            OrderBy(dimension=OrderBy.DimensionOrderBy(dimension_name=order_dim), desc=False)
        ]
    return client.run_report(req)


def rows(resp, dims, mets):
    out = []
    for row in resp.rows:
        item = {}
        for i, d in enumerate(dims):
            item[d] = row.dimension_values[i].value
        for i, m in enumerate(mets):
            item[m] = int(float(row.metric_values[i].value or 0))
        out.append(item)
    return out


def totals(client, days):
    data = rows(
        run(client, [], ["activeUsers", "screenPageViews", "sessions", "newUsers"], days, limit=1),
        [],
        ["activeUsers", "screenPageViews", "sessions", "newUsers"],
    )
    row = data[0] if data else {}
    return {
        "days": days,
        "users": row.get("activeUsers", 0),
        "views": row.get("screenPageViews", 0),
        "sessions": row.get("sessions", 0),
        "new_users": row.get("newUsers", 0),
    }


def main():
    out_path = sys.argv[1] if len(sys.argv) > 1 else "site.json"
    client = make_client()

    payload = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "property_id": PROPERTY.split("/")[-1],
        "status": "ok",
        "range7": totals(client, 7),
        "range30": totals(client, 30),
        "daily": [
            {"d": r["date"][:4] + "-" + r["date"][4:6] + "-" + r["date"][6:8],
             "views": r["screenPageViews"], "users": r["activeUsers"]}
            for r in rows(
                run(client, ["date"], ["screenPageViews", "activeUsers"], 30, limit=60, order_dim="date"),
                ["date"],
                ["screenPageViews", "activeUsers"],
            )
        ],
        "countries": [
            {"c": r["country"], "users": r["activeUsers"]}
            for r in rows(
                run(client, ["country"], ["activeUsers"], 30, limit=10, order_metric="activeUsers"),
                ["country"],
                ["activeUsers"],
            )
        ],
        # Only channel buckets - never referrer URLs or per-session detail.
        "channels": [
            {"c": r["sessionDefaultChannelGroup"], "users": r["activeUsers"]}
            for r in rows(
                run(
                    client,
                    ["sessionDefaultChannelGroup"],
                    ["activeUsers"],
                    30,
                    limit=8,
                    order_metric="activeUsers",
                ),
                ["sessionDefaultChannelGroup"],
                ["activeUsers"],
            )
        ],
    }

    page_rows = rows(
        run(
            client,
            ["pagePath", "pageTitle"],
            ["screenPageViews", "activeUsers"],
            30,
            limit=100,
            order_metric="screenPageViews",
        ),
        ["pagePath", "pageTitle"],
        ["screenPageViews", "activeUsers"],
    )
    payload["pages"] = [
        {"path": r["pagePath"], "title": r["pageTitle"], "views": r["screenPageViews"], "users": r["activeUsers"]}
        for r in page_rows
    ]
    payload["games"] = [
        {"path": p["path"], "title": p["title"], "views": p["views"], "users": p["users"]}
        for p in payload["pages"]
        if GAME_PATH.match(p["path"]) and p["path"] not in GAME_EXCLUDE
    ]

    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1, sort_keys=False)
        fh.write("\n")
    print("wrote %s: 7d users=%s views=%s | 30d users=%s views=%s" % (
        out_path,
        payload["range7"]["users"], payload["range7"]["views"],
        payload["range30"]["users"], payload["range30"]["views"],
    ))


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        traceback.print_exc()
        sys.exit(1)
