"""Write and check the caption, title and hashtags for every network from one note per video.

Each video gets one note in schedule/caption-notes.json:
    "43-guess-ice-cream-man.mp4": {
        "hook":  "Guess the boss 👀 Hint: hear that jingle?",   # same idea as the on-screen hook
        "ask":   "Did you get it before the reveal?",            # the question people answer in comments
        "detail": "One more sentence of context (optional).",
        "tag":   "guesstheboss",                                 # one topic hashtag, no #
        "yt_title": "Guess the zombie boss 👀 Hint: hear that jingle?",
        "yt_detail": "YouTube-only context, may name the answer (optional)."
    }

The rules each network gets (from the social skill, Dec 2026):
- Hook and question first. Instagram cuts captions at about 125 characters, so both
  sit in that first stretch on every network.
- Hashtags: TikTok 3-5, Instagram up to 5, Facebook up to 2 (they barely matter there),
  YouTube up to 3 in the description and none in the title (over 15 makes YouTube ignore all).
- Player hashtags (#zombiegame #mobilegame #indiegame + one topic tag), not #gamedev,
  which reaches other developers instead of players.
- Call to action: join the beta. TikTok has no bio link until 1,000 followers, so it points
  to our Instagram. YouTube is made for kids: no links, only "the link is on our channel page".
- No em dashes, no "Agree?" style bait, no lines a kid could read as a real-world instruction.

Usage:
    python3 tools/captions.py check            check every caption still waiting to post
    python3 tools/captions.py apply [video...] rewrite the waiting posts of these videos
                                               (all noted videos if none given) from their notes
"""

import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOTES = os.path.join(ROOT, "schedule", "caption-notes.json")
BUFFER = os.path.join(ROOT, "schedule", "buffer.json")
BUFFER_POSTED = os.path.join(ROOT, "schedule", "buffer-posted.json")
INSTAGRAM = os.path.join(ROOT, "schedule", "instagram.json")
INSTAGRAM_POSTED = os.path.join(ROOT, "schedule", "posted.json")

PLAYER_TAGS = ["zombiegame", "mobilegame", "indiegame"]
ABOUT = "GREENLINE is a co-op cube zombie shooter for iPhone and Android by Tufufal Studios."
HASHTAGS = {"tiktok": (3, 5), "instagram": (1, 5), "facebook": (0, 2), "youtube": (1, 3)}
FIRST_CHARS = 125
BANNED = ["—", "it's not ", "agree?", "thoughts?", "let that sink in", "read that again",
          "say goodbye to", "unlock the power", "next level", "here's the thing"]


def tags(*names):
    seen = []
    for n in names:
        if n and n not in seen:
            seen.append(n)
    return " ".join(f"#{n}" for n in seen)


def first(note):
    return f"{note['hook']} {note['ask']}"


def make(note):
    """Every network's text for one video."""
    detail = f"{note['detail']} " if note.get("detail") else ""
    return {
        "tiktok": {"caption": f"{first(note)} 👇 {detail}Join the GREENLINE beta: link on our IG @playgreenline2026 "
                              + tags(*PLAYER_TAGS, note["tag"])},
        "instagram": f"{first(note)} 👇\n\n{detail}Join the GREENLINE beta: link in bio.\n\n" + tags(*PLAYER_TAGS, note["tag"]),
        "facebook": {"caption": f"{first(note)}\n\n{detail}GREENLINE is a co-op zombie shooter for iPhone and Android. "
                                "Join the free beta: link on our Page. " + tags("zombiegame", "mobilegame")},
        "youtube": {"title": note["yt_title"],
                    "description": f"{note.get('yt_detail') or note.get('detail') or ''} {note['ask']}".strip()
                                   + f"\n\n{ABOUT} Beta signups are open: the link is on our channel page.\n\n"
                                   + tags(*PLAYER_TAGS)},
    }


def problems(net, block):
    """What breaks the rules in one network's text."""
    text = block if isinstance(block, str) else block.get("caption") or block.get("description", "")
    title = "" if isinstance(block, str) else block.get("title", "")
    found = []
    n = len(re.findall(r"#\w+", text))
    low, high = HASHTAGS[net]
    if net == "youtube" and "#" in title:
        found.append("hashtags in the YouTube title")
    if not low <= n <= high:
        found.append(f"{n} hashtags (wants {low} to {high})")
    if net != "youtube" and "?" not in text[:FIRST_CHARS]:
        found.append(f"no question in the first {FIRST_CHARS} characters")
    if net == "youtube" and re.search(r"https?://|www\.|\.com\b", text + title):
        found.append("a link (YouTube posts are made for kids: no links)")
    if net == "youtube" and len(title) > 100:
        found.append("title over 100 characters")
    for b in BANNED:
        if b in (text + title).lower():
            found.append(f"contains '{b}'")
    return found


def load(path, default):
    if not os.path.exists(path):
        return default
    with open(path) as f:
        return json.load(f)


def save(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")


def waiting():
    """(network, entry) for every post not handed to a network yet, Instagram's next slot excepted
    (a run may already be holding it until post time)."""
    buffer, ig = load(BUFFER, []), load(INSTAGRAM, [])
    handed = {(r["network"], r["date"]) for r in load(BUFFER_POSTED, []) if r.get("status") != "error"}
    out = [(net, e) for e in buffer for net in ("tiktok", "youtube", "facebook") if net in e and (net, e["date"]) not in handed]
    done = {r["date"] for r in load(INSTAGRAM_POSTED, [])}
    ig_left = sorted((e for e in ig if e["date"] not in done), key=lambda e: e["date"])
    out += [("instagram", e) for e in ig_left[1:]]
    return buffer, ig, out


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "check"
    notes = load(NOTES, {})
    buffer, ig, todo = waiting()
    if cmd == "apply":
        only = set(sys.argv[2:]) or set(notes)
        changed = 0
        for net, e in todo:
            video = os.path.basename(e["video"])
            if video not in only or video not in notes:
                continue
            text = make(notes[video])[net]
            if net == "instagram":
                e["caption"] = text
            else:
                e[net] = {**e[net], **text}  # keeps a YouTube-only "video"
            changed += 1
        save(BUFFER, buffer)
        save(INSTAGRAM, ig)
        print(f"Rewrote {changed} waiting posts.")
    bad = 0
    for net, e in todo:
        block = e["caption"] if net == "instagram" else e[net]
        for p in problems(net, block):
            bad += 1
            print(f"{net} {e['date']} {os.path.basename(e['video'])}: {p}")
    missing = sorted({os.path.basename(e["video"]) for _, e in todo} - set(notes))
    if missing:
        print("No caption note yet: " + ", ".join(missing))
    print(f"Checked {len(todo)} waiting posts: {bad} problems.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
