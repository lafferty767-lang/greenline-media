"""Post today's GREENLINE video to TikTok, YouTube Shorts and Facebook Reels through Buffer.

Reads schedule/buffer.json and, for each network, picks the oldest entry that is
due today or earlier (Pacific time) and not posted there yet. It hands that
video to the Buffer channel through Buffer's official API and records it in
schedule/buffer-posted.json. At most one video goes to each network per day,
and a missed or failed day is caught up on the next day.

GitHub often starts scheduled runs late, so the workflow runs a few times a day
and the first run asks Buffer to publish at each network's time from
schedule/post-times.json (Pacific). A run after that time publishes right away.
Later runs that day do nothing.

Each schedule entry has a date, a video path, and a block for each network it
should go to:
  "tiktok":   {"caption": "..."}
  "youtube":  {"title": "...", "description": "...", "video": "..."}  (video is optional,
              for a YouTube-only version of the clip)
  "facebook": {"caption": "..."}  (posted as a Reel)
A network with no channel connected in Buffer is skipped.

Env:
  BUFFER_API_KEY  Buffer personal API key (GitHub secret, never printed)
  DRY_RUN         "true" checks the key, the channels and the post fields by
                  saving a Buffer draft and deleting it again; nothing is published
  POST_DATE       optional YYYY-MM-DD to use instead of today (publishes right away)
  POST_AT         fallback Pacific time of day (HH:MM) for Buffer to publish, default 18:00
                  (schedule/post-times.json sets each network's time, and single days)
  POST_NOW        "true" publishes right away (manual runs)
  YOUTUBE_MADE_FOR_KIDS  "true" or "false", YouTube's audience setting
  YOUTUBE_GAP_MINUTES    minutes past 24 hours between YouTube posts, default 15 (see below)
  YOUTUBE_LATEST         latest Pacific time (HH:MM) a pushed-back YouTube post may go out, default 22:00

Buffer's free plan allows 1 YouTube Short per channel per 24 hours (a rolling 24 hours, not a calendar day).
Posting at the same time every day puts posts exactly 24 hours apart, so any delay on Buffer's side made the
next one "reach the daily posting limit" and fail (Dec 15 and Dec 18, 2026). Now each YouTube post goes out
at least 24 hours + YOUTUBE_GAP_MINUTES after the last one. That pushes YouTube a little later each day; once
it would pass YOUTUBE_LATEST, YouTube waits one day and starts again at its normal time. A daily-limit error is
retried the next day and no longer turns the run red. Neither does any YouTube error or refusal (Dec 30, 2026:
Buffer stopped automatic YouTube publishing on the free plan; each day's run still tries once, and YouTube
skips ahead to the newest due video) or a Buffer hiccup that a later try fixes (RETRYABLE).
  BUFFER_URL / MEDIA_URL / POLL_SECONDS / POLL_TRIES  optional overrides, for local tests
"""

import datetime
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

import post_time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEDULE = os.path.join(ROOT, "schedule", "buffer.json")
POSTED = os.path.join(ROOT, "schedule", "buffer-posted.json")
API = os.environ.get("BUFFER_URL", "https://api.buffer.com")
REPO = os.environ.get("GITHUB_REPOSITORY", "lafferty767-lang/greenline-media")
MEDIA = os.environ.get("MEDIA_URL", f"https://raw.githubusercontent.com/{REPO}/main").rstrip("/")
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "15"))
POLL_TRIES = int(os.environ.get("POLL_TRIES", "16"))
MADE_FOR_KIDS = os.environ.get("YOUTUBE_MADE_FOR_KIDS", "true").lower() == "true"
NETWORKS = {"tiktok": "TikTok", "youtube": "YouTube", "facebook": "Facebook"}
YT_GAP = datetime.timedelta(hours=24, minutes=int(os.environ.get("YOUTUBE_GAP_MINUTES", "15") or 15))
YT_LATEST = os.environ.get("YOUTUBE_LATEST", "22:00") or "22:00"
# "notification": at post time Buffer sends the TikTok video to the Buffer phone app, and Logan finishes it in TikTok
# with a trending sound. "automatic": Buffer posts it with nobody acting. Instagram, YouTube and Facebook stay automatic.
TIKTOK_SCHEDULING = os.environ.get("TIKTOK_SCHEDULING", "automatic").strip() or "automatic"
# "reminded" = a reminder went to the phone; whether it was then posted is up to Logan, so it counts as done.
FINAL = ("sent", "error", "reminded")
PACIFIC = ZoneInfo("America/Los_Angeles")

CHANNELS = """query($org: OrganizationId!) {
  channels(input: {organizationId: $org}) { id name service isDisconnected isLocked isQueuePaused }
}"""
CREATE = """mutation($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id status } }
    ... on MutationError { message }
  }
}"""
STATUS = """query($id: PostId!) {
  post(input: {id: $id}) { status externalLink error { message supportUrl } }
}"""
DELETE = """mutation($id: PostId!) {
  deletePost(input: {id: $id}) { __typename ... on DeletePostSuccess { id } }
}"""


def fail(msg):
    print(f"::error::{msg}")
    sys.exit(1)


def gql(key, query, variables=None, fatal=True):
    """Call Buffer's GraphQL API. Errors print Buffer's message only, so the key never reaches the log."""
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "User-Agent": "greenline-poster"}
    for attempt in range(4):
        req = urllib.request.Request(API, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 3:
                time.sleep(30 * 2 ** attempt)
                continue
            try:
                out = json.load(e)
            except Exception:
                out = {"errors": [{"message": f"HTTP {e.code} {e.reason}"}]}
        errors = out.get("errors") or []
        codes = [(err.get("extensions") or {}).get("code") for err in errors]
        if "RATE_LIMIT_EXCEEDED" in codes and attempt < 3:
            time.sleep(30 * 2 ** attempt)
            continue
        if out.get("data") is None or (errors and not out.get("data")):
            msg = "; ".join(f"{err.get('message')} ({code})" for err, code in zip(errors, codes)) or "no data"
            if "UNAUTHORIZED" in codes or "UNAUTHENTICATED" in codes:
                msg += ". The BUFFER_API_KEY secret was rejected: make a new key in Buffer and save it again."
            if not fatal:
                print(f"::warning::Buffer API: {msg}")
                return None
            fail(f"Buffer API: {msg}")
        for err in errors:
            print(f"::warning::Buffer API: {err.get('message')}")
        return out["data"]
    fail("Buffer API kept saying 'too many requests'.")


def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def save(posted):
    with open(POSTED, "w") as f:
        json.dump(posted, f, indent=2, ensure_ascii=False)
        f.write("\n")


def check(key, rec, tries=1):
    """Refresh a post record from Buffer until it is sent or failed (or tries run out)."""
    for i in range(tries):
        data = gql(key, STATUS, {"id": rec["post_id"]}, fatal=False)
        post = (data or {}).get("post")
        if post:
            rec["status"] = post["status"]
            if post.get("externalLink"):
                rec["link"] = post["externalLink"]
            if post.get("error"):
                rec["error"] = post["error"]["message"] + (f" ({post['error']['supportUrl']})" if post["error"].get("supportUrl") else "")
        if rec.get("status") in FINAL or i == tries - 1:
            return
        time.sleep(POLL_SECONDS)


def report(rec, problems):
    label = NETWORKS[rec["network"]]
    due = rec.get("due_at")
    if rec["status"] not in FINAL and due and datetime.datetime.fromisoformat(due) > datetime.datetime.now(datetime.timezone.utc):
        print(f"{label}: {rec['video']} is scheduled for {datetime.datetime.fromisoformat(due).astimezone(PACIFIC):%-I:%M %p} Pacific.")
    elif rec["status"] == "reminded":
        print(f"{label}: the reminder for {rec['video']} went to the Buffer phone app.")
    elif rec["status"] == "sent":
        print(f"{label}: {rec['video']} is live" + (f" at {rec['link']}" if rec.get("link") else "") + ".")
    elif rec["status"] == "error" and "daily posting limit" in rec.get("error", "").lower():
        # Buffer's 1-a-day YouTube limit: retried tomorrow, and posts now keep more than 24 hours apart.
        print(f"::warning::{label}: Buffer's daily limit stopped {rec['video']}. It goes out on the next day's run.")
    elif rec["status"] == "error" and (rec["network"] == "youtube" or any(t in rec.get("error", "").lower() for t in RETRYABLE)):
        # Buffer-side hiccups fix themselves on the next try, and YouTube gets ~0 views on the free plan, so
        # neither turns the run red (a red run emails Logan). The weekly tune-up reads these warnings.
        print(f"::warning::{label}: Buffer couldn't publish {rec['video']}: {rec.get('error', 'no reason given')}. It is tried again on the next day's run.")
    elif rec["status"] == "error":
        problems.append(f"{label}: Buffer couldn't publish {rec['video']}: {rec.get('error', 'no reason given')}. It will be tried again on the next run.")
    else:
        print(f"{label}: {rec['video']} is still publishing ({rec['status']}); the next run checks on it.")


RETRYABLE = ("temporarily", "try again in a few hours", "unable to process the media")


def last_youtube(posted):
    """When the newest YouTube post that Buffer tried to publish was due (or handed over, for a right-away post).
    Failed tries count too: Buffer counted them against the 1-a-day limit (Dec 28-30, 2026). A post Buffer
    refused outright never got a time, so it doesn't count."""
    times = [datetime.datetime.fromisoformat(r.get("due_at") or r["handed_at"]) for r in posted
             if r["network"] == "youtube" and (r.get("due_at") or r.get("handed_at"))]
    return max(times) if times else None


def youtube_time(posted, publish_at, now):
    """(publish time or None for right away, wait) for today's YouTube post, keeping it more than 24 hours
    after the last one. wait=True means it would land after YT_LATEST, so YouTube skips today."""
    last = last_youtube(posted)
    if not last:
        return publish_at, False
    earliest = (last + YT_GAP).astimezone(PACIFIC)
    if earliest <= (publish_at or now):
        return publish_at, False
    h, m = map(int, YT_LATEST.split(":"))
    if earliest > now.replace(hour=h, minute=m, second=0, microsecond=0):
        return None, True
    return max(earliest, now + datetime.timedelta(minutes=2)), False


def build_input(net, entry, channel_id):
    inp = {
        "channelId": channel_id,
        "schedulingType": "automatic",
        "mode": "shareNow",
        "assets": [{"video": {"url": f"{MEDIA}/{urllib.parse.quote(entry[net].get('video', entry['video']))}"}}],
    }
    if net == "tiktok":
        inp["text"] = entry["tiktok"]["caption"]
        inp["schedulingType"] = TIKTOK_SCHEDULING
    elif net == "facebook":
        inp["text"] = entry["facebook"]["caption"]
        inp["metadata"] = {"facebook": {"type": "reel"}}  # a first comment needs a paid Buffer plan
    else:
        yt = entry["youtube"]
        inp["text"] = yt.get("description", "")
        inp["metadata"] = {"youtube": {
            "title": yt["title"],
            "categoryId": "20",  # Gaming
            "privacy": "public",
            "madeForKids": MADE_FOR_KIDS,
            "notifySubscribers": True,
        }}
    return inp


def main():
    dry = os.environ.get("DRY_RUN", "false").lower() == "true"
    now = datetime.datetime.now(PACIFIC)
    day = os.environ.get("POST_DATE") or now.date().isoformat()
    right_away = bool(os.environ.get("POST_DATE")) or os.environ.get("POST_NOW", "false").lower() == "true"

    def publish_time(net):
        """Each network's own time today (schedule/post-times.json), or None to publish right away:
        a manual post, or that time is under 10 minutes away (or past)."""
        h, m = map(int, post_time.post_at_for(day, os.environ.get("POST_AT", "18:00"), network=net).split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return None if right_away or at - now < datetime.timedelta(minutes=10) else at
    schedule = load(SCHEDULE, [])
    posted = load(POSTED, [])

    # A TikTok post still waiting in Buffer under the other scheduling type (TIKTOK_SCHEDULING was changed since):
    # it gets deleted below so this run posts it again the new way.
    utc_now = datetime.datetime.now(datetime.timezone.utc)
    redo = [r for r in posted if r["network"] == "tiktok" and r.get("status") not in FINAL
            and r.get("scheduling", "automatic") != TIKTOK_SCHEDULING
            and r.get("due_at") and datetime.datetime.fromisoformat(r["due_at"]) > utc_now]

    # Nothing to do (every network has today's post and nothing earlier is pending): skip the API calls.
    pending = [r for r in posted if r.get("status") not in FINAL and r["posted_on"] < day]
    if not dry and not pending and not redo and all(any(r["network"] == net and r["posted_on"] == day for r in posted) or not any(net in e for e in schedule) for net in NETWORKS):
        print(f"Everything for {day} is already handed to Buffer.")
        return

    key = os.environ.get("BUFFER_API_KEY", "").strip()
    if not key:
        print("::notice::BUFFER_API_KEY secret isn't set, so nothing was posted. Add it in Settings > Secrets and variables > Actions to turn TikTok and YouTube posting on.")
        return

    orgs = gql(key, "query { account { organizations { id name } } }")["account"]["organizations"]
    if not orgs:
        fail("This Buffer key can't see a Buffer organization.")
    channels = gql(key, CHANNELS, {"org": orgs[0]["id"]})["channels"]
    problems = []

    for rec in ([] if dry else redo):
        gone = gql(key, DELETE, {"id": rec["post_id"]}, fatal=False)
        if (gone or {}).get("deletePost", {}).get("__typename") == "DeletePostSuccess":
            posted.remove(rec)
            print(f"TikTok: {rec['video']} was waiting as a {rec.get('scheduling', 'automatic')} post, so it was deleted and posts as {TIKTOK_SCHEDULING} instead.")
        else:
            problems.append(f"TikTok: couldn't delete the waiting {rec.get('scheduling')} post for {rec['video']}. Delete it at publish.buffer.com.")
    save(posted)

    # Posts from earlier runs that were still publishing: see how they ended.
    yesterday = (datetime.date.fromisoformat(day) - datetime.timedelta(days=1)).isoformat()
    for rec in posted:
        if rec.get("status") not in FINAL and rec["posted_on"] < day:
            check(key, rec)
            if rec.get("scheduling") == "notification" and rec["status"] not in FINAL:
                rec["status"] = "reminded"  # Buffer keeps reminder posts open; the reminder time has passed
            report(rec, problems)
            if rec["status"] not in FINAL and rec["posted_on"] < yesterday:
                problems.append(f"{NETWORKS[rec['network']]}: {rec['video']} has been stuck in Buffer since {rec['posted_on']}. Check it at publish.buffer.com.")
    save(posted)

    for net, label in NETWORKS.items():
        channel = next((c for c in channels if c["service"] == net), None)
        if not channel:
            print(f"::notice::No {label} channel is connected in Buffer, so {label} was skipped.")
            continue
        if channel["isDisconnected"] or channel["isLocked"] or channel["isQueuePaused"]:
            state = "disconnected" if channel["isDisconnected"] else "locked" if channel["isLocked"] else "paused"
            problems.append(f"{label} ({channel['name']}) is {state} in Buffer. Reconnect or unpause it at publish.buffer.com.")
            continue

        if not dry and any(r["network"] == net and r["posted_on"] == day for r in posted):
            print(f"{label}: already handed to Buffer on {day}, skipping.")  # a failed post is retried tomorrow
            continue
        done = {r["date"] for r in posted if r["network"] == net and r.get("status") != "error"}
        waiting = sorted((e for e in schedule if net in e and e["date"] not in done), key=lambda e: e["date"])
        due = [e for e in waiting if e["date"] <= day]
        if dry and not due:
            due = waiting  # a test run checks the next upcoming post instead
        if not due:
            print(f"{label}: nothing due on {day}.")
            continue
        entry = due[0]
        if net == "youtube":
            entry = due[-1]  # after days YouTube couldn't post, skip ahead to today's video so it matches the others
        publish_at = publish_time(net)
        if net == "youtube" and not dry:
            publish_at, wait = youtube_time(posted, publish_at, now)
            if wait:
                last = last_youtube(posted).astimezone(PACIFIC)
                print(f"::notice::YouTube: the last post was due {last:%b %-d %-I:%M %p} Pacific and Buffer's free plan allows "
                      f"1 YouTube post per 24 hours, so {entry['video']} waits until tomorrow.")
                continue
        print(f"{label} ({channel['name']}): posting {entry['video']} (scheduled {entry['date']})" + ("  (dry run)" if dry else ""))

        inp = build_input(net, entry, channel["id"])
        if dry:
            inp.update(mode="addToQueue", saveToDraft=True)
        elif publish_at:
            inp.update(mode="customScheduled", dueAt=publish_at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z"))
        result = gql(key, CREATE, {"input": inp})["createPost"]
        if not result.get("post") and inp["schedulingType"] == "notification":
            # Reminders not allowed (plan, app or channel): post it automatically today rather than skip the day.
            print(f"::warning::{label}: Buffer refused a reminder post ({result.get('message') or result.get('__typename')}), so it posts automatically instead.")
            inp["schedulingType"] = "automatic"
            result = gql(key, CREATE, {"input": inp})["createPost"]
        if not result.get("post"):
            why = result.get("message") or result.get("__typename")
            if not dry:  # note it so the next runs today don't try (and fail) again; tomorrow's run retries
                posted.append({"network": net, "date": entry["date"], "video": entry["video"], "posted_on": day,
                               "status": "error", "scheduling": inp["schedulingType"], "error": f"refused: {why}"})
                save(posted)
            if net == "youtube":
                # Dec 30, 2026: "Automatic publishing to YouTube is not available on the Free plan right now."
                print(f"::warning::{label}: Buffer refused {entry['video']}: {why.rstrip('.')}. It is tried again on the next day's run.")
            else:
                problems.append(f"{label}: Buffer refused {entry['video']}: {why}")
            continue
        post = result["post"]

        if dry:
            gone = gql(key, DELETE, {"id": post["id"]}, fatal=False)
            print(f"Dry run OK: Buffer accepted the {label} post as a draft" + (" and it was deleted again." if gone else " (delete it in Buffer's Drafts)."))
            continue

        rec = {"network": net, "date": entry["date"], "video": entry["video"], "posted_on": day,
               "post_id": post["id"], "status": post["status"], "scheduling": inp["schedulingType"]}
        if publish_at:
            rec["due_at"] = publish_at.astimezone(datetime.timezone.utc).isoformat()
        else:
            rec["handed_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
        posted.append(rec)
        save(posted)
        if not publish_at:
            check(key, rec, POLL_TRIES)
            save(posted)
        report(rec, problems)

    for p in problems:
        print(f"::error::{p}")
    if problems:
        sys.exit(1)


if __name__ == "__main__":
    main()
