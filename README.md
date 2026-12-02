# GREENLINE media

Public promo videos for GREENLINE, the co-op cube zombie shooter by Tufufal Studios.
Files here are linked by the social media scheduler, so only finished promo content goes in this repo.

- `videos/` vertical 1080x1920 clips for TikTok, Instagram Reels and YouTube Shorts
- `tools/make-beta-form.gs` Google Apps Script that creates the beta signup form
- `schedule/instagram.json` which Reel posts on which day (Pacific time); `schedule/posted.json` records what already went out
- `poster/post_instagram.py` + `.github/workflows/instagram.yml` post the day's Reel every evening using the `IG_TOKEN` secret (a Facebook Page key for the GREENLINE Page linked to @playgreenline2026)
- `schedule/buffer.json` which video goes to TikTok and YouTube Shorts on which day (Pacific time); `schedule/buffer-posted.json` records what went out
- `poster/post_buffer.py` + `.github/workflows/buffer.yml` send the day's video to TikTok and YouTube every evening through Buffer's official API, using the `BUFFER_API_KEY` secret (a personal key from a free Buffer account with both channels connected)
- `schedule/post-times.json` what time (Pacific) each network posts: Facebook 3:30 pm, TikTok and Instagram 7 pm, YouTube 6 pm
- `schedule/video-formats.json` the format of every video (guess-reveal, funny, vote-pick, ...); add each new video
- `schedule/caption-notes.json` + `tools/captions.py` one note per video (hook, question, topic tag) becomes each network's caption, title and hashtags; `python3 tools/captions.py check` checks every waiting post against the rules
- `poster/stats.py` + `.github/workflows/stats.yml` collect the numbers every morning: `stats/latest.json` (all posts), `stats/first-days.json` (each post's views 1.5 to 4 days in) and `stats/formats.md` (which formats get reach)
- `tools/make_post.py` + `tools/posts.json` turn 16:9 gameplay clips into the vertical posts (logo, hook lines, burned-in captions, boss-card pans)
- `weekly/` the week's posting pack: video links, captions, YouTube titles and how to schedule them by hand
