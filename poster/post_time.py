"""What time of day (Pacific) a day's post goes out on each network.

schedule/post-times.json looks like
    {"default": "18:00",
     "networks": {"facebook": "15:30", "tiktok": "19:00"},
     "dates": {"2026-12-25": "12:00", "2026-12-31": {"tiktok": "21:00"}}}
A day listed under "dates" uses that time (for every network, or only the networks
it names); otherwise a network listed under "networks" uses its own time; every
other post uses "default". If the file is missing or broken, the fallback passed
in is used, so a bad edit to that file can never stop the daily post.
"""

import json
import os
import re

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "schedule", "post-times.json")
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def post_at_for(day, fallback="18:00", path=PATH, network=None):
    """The HH:MM (Pacific) to post at on day (YYYY-MM-DD), on network if one is given."""
    try:
        with open(path) as f:
            times = json.load(f)
        chosen = times.get("dates", {}).get(day)
        if isinstance(chosen, dict):
            chosen = chosen.get(network)
        chosen = chosen or (times.get("networks") or {}).get(network) or times.get("default") or fallback
    except (OSError, ValueError, AttributeError):
        return fallback
    if not isinstance(chosen, str) or not HHMM.match(chosen):
        print(f"::warning::schedule/post-times.json has a time that isn't HH:MM for {day}" + (f" on {network}" if network else "") + f", so {fallback} is used.")
        return fallback
    return chosen
