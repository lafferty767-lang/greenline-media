"""Collect how each posted GREENLINE video is doing and save it to stats/latest.json.

It also keeps stats/first-days.json, each post's first numbers from 30 to 96 hours after
it went out (so videos of different ages can be compared fairly), and writes
stats/formats.md: which kinds of video (schedule/video-formats.json) get the most reach.

Read-only. Buffer gives the numbers for TikTok, YouTube Shorts and Facebook Reels
(Buffer refreshes them about once a day), and the Instagram key gives likes and
comments for each Reel (plus views and reach when the key is allowed to read insights).

Env:
  BUFFER_API_KEY  Buffer personal API key (GitHub secret, never printed)
  IG_TOKEN        Instagram key (GitHub secret, never printed)
Either one may be missing; that network is then skipped.
"""

import datetime
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import post_buffer as pb  # noqa: E402
import post_instagram as ig  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "stats", "latest.json")
EARLY = os.path.join(ROOT, "stats", "first-days.json")
SUMMARY = os.path.join(ROOT, "stats", "formats.md")
FORMATS = os.path.join(ROOT, "schedule", "video-formats.json")
EARLY_HOURS = (30, 96)  # Buffer refreshes numbers about once a day, so the first reading lands 1.5 to 4 days in
VIEWS = {"tiktok": ("views",), "youtube": ("views",), "facebook": ("impressions", "reach"), "instagram": ("views", "reach")}
LABELS = {"tiktok": "TikTok", "instagram": "Instagram", "facebook": "Facebook", "youtube": "YouTube Shorts"}
BATCH = 8
INSIGHTS = "views,reach,likes,comments,saved,shares,total_interactions,ig_reels_avg_watch_time"


def buffer_stats(key):
    posted = [r for r in pb.load(pb.POSTED, []) if r.get("post_id") and r.get("status") == "sent"]
    rows = []
    for i in range(0, len(posted), BATCH):
        chunk = posted[i:i + BATCH]
        parts = [
            f'p{n}: post(input: {{id: "{r["post_id"]}"}}) '
            "{ id status metricsUpdatedAt metrics { type name value unit } }"
            for n, r in enumerate(chunk)
        ]
        data = pb.gql(key, "query {\n" + "\n".join(parts) + "\n}", fatal=False) or {}
        for n, r in enumerate(chunk):
            post = data.get(f"p{n}") or {}
            metrics = {m["type"]: m["value"] for m in post.get("metrics") or []}
            rows.append({
                "network": r["network"], "date": r["date"], "video": os.path.basename(r["video"]),
                "link": r.get("link"), "posted": r.get("due_at"), "updated": post.get("metricsUpdatedAt"),
                "metrics": metrics,
            })
    return rows


def instagram_stats(token):
    graph, token, ig_id, username = ig.find_account(token)
    account = ig.call("GET", f"{graph}/{ig_id}", token, {"fields": "followers_count,media_count"}, fatal=False) or {}
    rows, insights_ok = [], True
    for r in ig.load(ig.POSTED, []):
        if not r.get("media_id"):
            continue
        fields = "like_count,comments_count,permalink,timestamp"
        media = ig.call("GET", f"{graph}/{r['media_id']}", token, {"fields": fields}, fatal=False, warn=False) or {}
        metrics = {k: media[k] for k in ("like_count", "comments_count") if k in media}
        if insights_ok:
            got = ig.call("GET", f"{graph}/{r['media_id']}/insights", token, {"metric": INSIGHTS}, fatal=False)
            if got is None:
                insights_ok = False  # this key can't read insights; don't ask again for every Reel
            for m in (got or {}).get("data", []):
                values = m.get("values") or [{}]
                metrics[m["name"]] = values[0].get("value")
        rows.append({
            "network": "instagram", "date": r["date"], "video": os.path.basename(r["video"]),
            "link": media.get("permalink"), "posted": media.get("timestamp"), "metrics": metrics,
        })
    return {"username": username, **account}, rows


def table(rows):
    lines = ["| Network | Slot | Video | Numbers |", "| --- | --- | --- | --- |"]
    for r in sorted(rows, key=lambda r: (r["network"], r["date"])):
        nums = ", ".join(f"{k} {v:g}" if isinstance(v, (int, float)) else f"{k} {v}" for k, v in r["metrics"].items())
        lines.append(f"| {r['network']} | {r['date']} | {r['video']} | {nums or 'no numbers yet'} |")
    return "\n".join(lines)


def when(text):
    try:
        return datetime.datetime.fromisoformat(text.replace("Z", "+00:00")) if text else None
    except ValueError:
        return None


def views(row):
    """The network's main reach number for a post (None if the network doesn't give one)."""
    for k in VIEWS.get(row["network"], ()):
        if isinstance(row["metrics"].get(k), (int, float)):
            return row["metrics"][k]
    return None


def keep_early(rows, collected, path=EARLY):
    """Add each post's first reading 30-96 hours after it went out to stats/first-days.json."""
    early = pb.load(path, [])
    have = {(e["network"], e["date"], e["video"]) for e in early}
    for r in rows:
        posted, measured = when(r.get("posted")), when(r.get("updated")) or collected
        if not posted or (r["network"], r["date"], r["video"]) in have:
            continue
        hours = (measured - posted).total_seconds() / 3600
        if EARLY_HOURS[0] <= hours <= EARLY_HOURS[1]:
            early.append({"network": r["network"], "date": r["date"], "video": r["video"],
                          "hours": round(hours), "metrics": r["metrics"]})
    early.sort(key=lambda e: (e["date"], e["network"]))
    with open(path, "w") as f:
        json.dump(early, f, indent=2, ensure_ascii=False)
        f.write("\n")
    return early


def avg(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def show(n, unit=""):
    return "-" if n is None else f"{n:,.0f}{unit}"


def format_report(rows, early, formats, collected):
    """stats/formats.md: for each network, every video format ranked by its average views."""
    videos = formats.get("videos", {})
    names = formats.get("formats", {})
    first = {(e["network"], e["date"], e["video"]): views(e) for e in early}
    out = [f"# Which videos get reach\n",
           f"Updated {collected:%b %-d, %Y}. Made by poster/stats.py every morning from stats/latest.json, "
           "stats/first-days.json and schedule/video-formats.json.\n",
           "**How to read it.** *First 2 days* is each post's views 1.5 to 4 days after it went out, the fairest way "
           "to compare videos of different ages. *So far* is all views up to today. *Watched* is the average watch "
           "time as a share of the video's length (over 100% means people watched it again). Pick next week's "
           "videos so about 4 in 5 use the top formats and 1 in 5 tries something new. Signups per video can't be "
           "shown yet: that needs the signup form's answers sheet.\n"]
    for net in ("tiktok", "facebook", "instagram", "youtube"):
        mine = [r for r in rows if r["network"] == net]
        if not mine:
            continue
        groups = {}
        for r in mine:
            groups.setdefault(videos.get(r["video"], {}).get("format", "untagged"), []).append(r)
        table = []
        for fmt, rs in groups.items():
            def watched(r):
                secs = videos.get(r["video"], {}).get("seconds")
                t = r["metrics"].get("averageTimeWatched")
                return 100 * t / secs if isinstance(t, (int, float)) and secs else None
            best = max(rs, key=lambda r: views(r) or r["metrics"].get("like_count") or 0)
            table.append({
                "format": fmt, "posts": len(rs),
                "first": avg(first.get((r["network"], r["date"], r["video"])) for r in rs),
                "so_far": avg(views(r) for r in rs), "watched": avg(watched(r) for r in rs),
                "likes": avg(r["metrics"].get("reactions", r["metrics"].get("like_count")) for r in rs),
                "comments": sum(r["metrics"].get("comments", r["metrics"].get("comments_count")) or 0 for r in rs),
                "shares": sum(r["metrics"].get("shares") or 0 for r in rs),
                "best": best["video"].removesuffix(".mp4"),
            })
        table.sort(key=lambda t: (t["first"] is None, -(t["first"] or 0), -(t["so_far"] or 0), -(t["likes"] or 0)))
        out.append(f"## {LABELS[net]}\n")
        out.append("| Format | Posts | Views, first 2 days | Views so far | Watched | Likes | Comments | Shares | Best video |")
        out.append("| --- | --: | --: | --: | --: | --: | --: | --: | --- |")
        for t in table:
            out.append(f"| {t['format']} | {t['posts']} | {show(t['first'])} | {show(t['so_far'])} | {show(t['watched'], '%')} "
                       f"| {show(t['likes'])} | {t['comments']} | {t['shares']} | {t['best']} |")
        out.append("")
    untagged = sorted({r["video"] for r in rows if r["video"] not in videos})
    if untagged:
        out.append("**Not tagged yet** (add them to schedule/video-formats.json): " + ", ".join(untagged) + "\n")
    out.append("## The formats\n")
    out += [f"- **{k}**: {v}" for k, v in names.items()]
    return "\n".join(out) + "\n"


def main():
    out = {"collected": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"), "posts": []}
    key = os.environ.get("BUFFER_API_KEY", "").strip()
    if key:
        out["posts"] += buffer_stats(key)
    else:
        print("::notice::No BUFFER_API_KEY, skipping TikTok, YouTube and Facebook.")
    token = os.environ.get("IG_TOKEN", "").strip()
    if token:
        try:
            out["instagram_account"], rows = instagram_stats(token)
            out["posts"] += rows
        except SystemExit:
            print("::warning::Instagram numbers were skipped this time.")
    else:
        print("::notice::No IG_TOKEN, skipping Instagram.")
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    collected = when(out["collected"])
    early = keep_early(out["posts"], collected)
    report = format_report(out["posts"], early, pb.load(FORMATS, {}), collected)
    with open(SUMMARY, "w") as f:
        f.write(report)
    text = table(out["posts"])
    print(text)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(report + "\n## Every post\n\n" + text + "\n")


if __name__ == "__main__":
    main()
