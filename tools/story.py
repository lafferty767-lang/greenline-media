#!/usr/bin/env python3
"""Story shorts for GREENLINE: a voice-over, captions locked to the voice, zooms and fast cuts (1080x1920, 30 fps).

Usage: python3 tools/story.py OUT_DIR [name ...]

Why this style (Dec 15, 2026): our 6-8 s text-on-gameplay videos stall at 80-460 views. The indie game
videos that took off had a voice telling you what is happening, a hook in the first second, faster edits
and something worth commenting on. Logan's notes on the first samples: more engaging, a better
voice-over, captions and style that don't look AI-made. So every story short has:

  hook       a native-looking text box (white box, black text, like the apps' own text tool) on frame 1,
             and the voice starting at 0 s with a curiosity line
  voice      one narrator voice for the channel (Kokoro "af_heart", its best-rated voice; free, Apache 2.0,
             made on this machine, not a real person). No pitch tricks: they made the first samples sound fake.
  captions   1-3 words at a time in heavy Montserrat with a thick outline, the spoken word in Glo green.
             Word times come from aligning the line with the same words spoken one by one (DTW on MFCCs),
             so the captions follow the real voice instead of a guess.
  tricks     freeze-frame character intros with a name tag, a countdown to make people guess, a boom and
             flash on the reveal, a whoosh on every cut, a punchline, and a question that is easy to answer
  safe zone  all text between y 220 and 1400 and clear of the right-hand buttons
  music      its own track per video (tools/music.py: quiz, sneaky, sad, phonk or chip, key and hook picked by
             seed), with the drop landing on the video's big moment. Logan, Dec 15: the old beat was the same in
             every video and not catchy. Played with the free GeneralUser GS SoundFont; get it once with
  curl -L -o ~/.cache/sf2/GeneralUser-GS.sf2 \\
    https://raw.githubusercontent.com/mrbumpy409/GeneralUser-GS/main/GeneralUser-GS.sf2
  pip install tinysoundfont --no-deps

The voice model files live in ~/.cache/kokoro (KOKORO_DIR). Get them once with:
  pip install kokoro-onnx soundfile librosa
  curl -L -o ~/.cache/kokoro/kokoro-v1.0.int8.onnx \\
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
  curl -L -o ~/.cache/kokoro/voices-v1.0.bin \\
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
"""

import hashlib
import json
import os
import re
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import music  # noqa: E402
import shorts as S  # noqa: E402
import sound  # noqa: E402

W, H, FPS = S.W, S.H, S.FPS
KOKORO_DIR = os.environ.get("KOKORO_DIR", os.path.expanduser("~/.cache/kokoro"))
VOICE_CACHE = os.path.expanduser("~/.cache/greenline-voice")
S.FONTS["Montserrat.ttf"] = "ofl/montserrat/Montserrat%5Bwght%5D.ttf"

NARRATOR = ("af_heart", 1.1)       # Kokoro voice and speaking speed
STORYTELLER = ("am_michael", 1.0)  # flat, calm young male voice, like the Roblox story narrators ("In this town")
CAP_X, CAP_Y, CAP_W = 510, 1180, 820  # caption centre and width: safe zone, clear of the right-hand buttons
HOOK_Y = 300                       # hook box centre: below the apps' top tabs
GLO = (150, 255, 70, 255)

_tts = None


def _kokoro():
    global _tts
    if _tts is None:
        from kokoro_onnx import Kokoro
        _tts = Kokoro(os.path.join(KOKORO_DIR, "kokoro-v1.0.int8.onnx"), os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
    return _tts


def _trim(x, sr, thr=0.006):
    loud = np.nonzero(np.abs(x) > thr)[0]
    if not len(loud):
        return x
    pad = int(0.012 * sr)
    return x[max(0, loud[0] - pad): loud[-1] + pad]


def _speak(text):
    samples, sr = _kokoro().create(text, voice=NARRATOR[0], speed=NARRATOR[1], lang="en-us")
    return _trim(np.asarray(samples, np.float32), sr), sr


def _align(line, sr, words):
    """When each word starts and ends in `line`: speak the words one by one, then warp that onto the line."""
    import librosa
    hop = int(0.01 * sr)
    gap = np.zeros(int(0.04 * sr), np.float32)
    pieces, bounds, pos = [], [], 0
    for w in words:
        piece, _ = _speak(re.sub(r"[^\w'-]", "", w) or w)
        bounds.append((pos, pos + len(piece)))
        pieces += [piece, gap]
        pos += len(piece) + len(gap)
    ref = np.concatenate(pieces)

    def feats(x):
        return librosa.feature.mfcc(y=x, sr=sr, n_mfcc=20, hop_length=hop, n_fft=int(0.025 * sr))

    A, B = feats(ref), feats(line)
    _, path = librosa.sequence.dtw(X=A, Y=B, metric="cosine")
    first = {}
    for i, j in path[::-1]:
        first.setdefault(int(i), int(j))

    def when(sample):
        return first[min(sample // hop, A.shape[1] - 1)] * hop / sr

    out, last = [], 0.0
    for w, (a, b) in zip(words, bounds):
        start = max(last, when(a))
        end = max(start + 0.05, when(b))
        out.append((w, round(start, 3), round(end, 3)))
        last = start
    return out


def tts(text):
    """(stereo float32 at sound.SR, [(word, start s, end s)]) for one narrator line, cached on disk."""
    os.makedirs(VOICE_CACHE, exist_ok=True)
    key = hashlib.sha1(f"v2|{NARRATOR}|{text}".encode()).hexdigest()[:16]
    wav, meta = (os.path.join(VOICE_CACHE, key + ext) for ext in (".wav", ".json"))
    if not (os.path.exists(wav) and os.path.exists(meta)):
        import soundfile as sf
        line, sr = _speak(text)
        times = _align(line, sr, text.split())
        sf.write(wav, line, sr)
        json.dump(times, open(meta, "w"))
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", wav, "-f", "f32le", "-ac", "2", "-ar", str(sound.SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(out, np.float32).reshape(-1, 2), [tuple(x) for x in json.load(open(meta))]


def chunks(times, most=3):
    """Caption cards of up to `most` words, breaking after punctuation."""
    out, cur = [], []
    for item in times:
        cur.append(item)
        if len(cur) == most or item[0][-1] in ".,!?":
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def caption(words, lit, size=92):
    """A caption card: heavy white words with a thick black outline and a hard shadow; the spoken word in green."""
    txt = [w.upper() for w in words]
    while True:
        f = S.font("Montserrat.ttf", size, "Black")
        space = f.getlength(" ") + max(6, size // 8) * 1.2  # the outline eats into the gap
        widths = [f.getlength(w) for w in txt]
        total = sum(widths) + space * (len(txt) - 1)
        if total <= CAP_W or size <= 44:
            break
        size -= 4
    stroke = max(6, size // 8)
    asc, desc = f.getmetrics()
    img = Image.new("RGBA", (int(total + 2 * stroke + 20), asc + desc + 2 * stroke + 20))
    d = ImageDraw.Draw(img)
    for layer in ("shadow", "text"):
        x = stroke + 10
        for i, (w, wd) in enumerate(zip(txt, widths)):
            if layer == "shadow":
                d.text((x, stroke + 9), w, font=f, fill=(0, 0, 0, 150), stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
            else:
                d.text((x, stroke + 2), w, font=f, fill=GLO if i == lit else S.WHITE, stroke_width=stroke, stroke_fill=S.INK)
            x += wd + space
    return img


def text_box(lines, size=66, weight="ExtraBold"):
    """Text in white rounded boxes, one per line, like the apps' own text tool (sentence case reads as human)."""
    f = S.font("Montserrat.ttf", size, weight)
    asc, desc = f.getmetrics()
    lh, padx, pady = asc + desc, 26, 12
    widths = [f.getlength(t) for t in lines]
    img = Image.new("RGBA", (int(max(widths) + 2 * padx + 8), len(lines) * (lh + 2 * pady) + 8))
    d = ImageDraw.Draw(img)
    y = 4
    for t, w in zip(lines, widths):
        x = (img.width - w) / 2
        d.rounded_rectangle((x - padx, y, x + w + padx, y + lh + 2 * pady), radius=18, fill=(255, 255, 255, 255))
        d.text((x, y + pady), t, font=f, fill=(12, 12, 14, 255))
        y += lh + 2 * pady - 2
    return img


def name_tag(text):
    """A small text box with a pointer under it, for freeze-frame character intros."""
    box = text_box([text], size=62)
    img = Image.new("RGBA", (box.width, box.height + 26))
    img.alpha_composite(box)
    cx = img.width // 2
    ImageDraw.Draw(img).polygon([(cx - 20, box.height - 6), (cx + 20, box.height - 6), (cx, box.height + 22)],
                                fill=(255, 255, 255, 255))
    return img


class Shot:
    """A piece of a clip: src from clip second s0 for `length` output seconds at `speed` (0 = freeze frame),
    zooming z0 -> z1 around (cx, cy) in clip pixels. punch: a quick push-in on the cut; hit: output second of
    a big moment (flash + shake + boom)."""

    def __init__(self, src, s0, length, speed=1.0, z0=1.0, z1=None, cx=540, cy=960, punch=True, hit=None, gain=1.0):
        self.src, self.s0, self.length, self.speed = src, s0, length, speed
        self.z0, self.z1 = z0, (z0 if z1 is None else z1)
        self.cx, self.cy, self.punch, self.hit, self.gain = cx, cy, punch, hit, gain
        self.frames = None

    def load(self):
        if self.frames is None:
            self.frames = S.Clip(self.src, self.s0, self.s0 + self.length * self.speed + 0.15, (0, 0, 1080, 1920), (W, H), fps=FPS)
        return self.frames

    def unload(self):
        self.frames = None

    def frame(self, u):
        img = self.load().at(u * self.speed)
        z = self.z0 + (self.z1 - self.z0) * S.smooth(u / max(1e-6, self.length))
        if self.punch:
            z *= 1 + 0.06 * S.decay(u, 0, 0.22)
        dx = dy = 0.0
        if self.hit is not None and u >= self.hit:
            a = 24 * S.decay(u, self.hit, 0.35)
            dx, dy = a * np.sin(u * 91), a * np.cos(u * 77)
            z *= 1 + 0.06 * S.decay(u, self.hit, 0.4)
        if z > 1.001 or dx or dy:
            cw, ch = W / z, H / z
            x = min(max(self.cx - cw / 2 + dx, 0), W - cw)
            y = min(max(self.cy - ch / 2 + dy, 0), H - ch)
            img = img.resize((W, H), Image.BILINEAR, box=(x, y, x + cw, y + ch))
        if self.hit is not None and u >= self.hit:
            img = S.flash(img, 0.7 * S.decay(u, self.hit, 0.18))
        return img

    def audio(self):
        if self.speed <= 0:
            return np.zeros((int(self.length * sound.SR), 2), np.float32)
        af = f"aresample={sound.SR}"
        if self.speed != 1:  # atempo takes 0.5-2.0 per step, so chain it for slower or faster
            k, steps = self.speed, []
            while k < 0.5 or k > 2.0:
                steps.append(0.5 if k < 0.5 else 2.0)
                k /= steps[-1]
            af = ",".join(f"atempo={x:.4f}" for x in steps + [k]) + "," + af
        raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{self.s0:.3f}", "-t", f"{self.length * self.speed:.3f}",
                              "-i", os.path.join(S.ROOT, self.src), "-vn", "-af", af, "-ac", "2", "-f", "f32le", "-"],
                             capture_output=True, check=True).stdout
        return S.faded(np.frombuffer(raw, np.float32).reshape(-1, 2))


def duck(voice, others, depth=0.45):
    """Gain curve for the other sounds: down to `depth` while the voice talks, with soft edges."""
    lvl = np.abs(voice).max(axis=1)
    win = int(0.12 * sound.SR)
    talk = np.convolve((lvl > 0.02).astype(np.float32), np.ones(win, np.float32) / win, mode="same")
    talk = np.clip(talk * 3, 0, 1)
    return others * (1 - (1 - depth) * talk)[:, None]


def wav(path, t0=0.0, length=None):
    """Stereo float32 at sound.SR from an audio file in the project folder (for `extra`)."""
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{t0:.3f}"] + (["-t", f"{length:.3f}"] if length else [])
                         + ["-i", os.path.join(S.ROOT, path), "-vn", "-ac", "2", "-ar", str(sound.SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return S.faded(np.frombuffer(raw, np.float32).reshape(-1, 2), ms=40)


def breaths(t0, t1, every, drop=None, gain=0.5):
    """Rhythmic training breaths for sfx: a "huss" exhale on each beat and a soft inhale halfway between.
    Beats line up with `drop` (the music's drop) when given."""
    k0 = t0 if drop is None else drop - every * np.floor((drop - t0) / every)
    out, t = [], k0
    while t < t1 - 0.2:
        out.append(("huss" if len(out) % 4 == 0 else "huss2", t, gain))
        if t + every / 2 < t1 - 0.25:
            out.append(("inhale", t + every / 2 - 0.13, gain * 0.45))
        t += every
    return out


def story(out, shots, lines, hook=(), tags=(), count=None, song=None, clip_gain=0.6, sfx=(), cap_y=CAP_Y,
          hook_until=None, hook_y=HOOK_Y, hook2=None, extra=(), voice=None, cut_sfx=True):
    """shots: [Shot]; lines: [(output second, text)] for the narrator; hook: text-box lines on frame 1 (kept until
    hook_until, default the whole video); tags: [(text, x, y, from s, to s)] name tags; count: (start s, n) counts
    n..1 a second apart; song: music.track() arguments plus "gain" (style, drop, seed, bpm, cut, accents);
    sfx: [(name, second, gain)]; cap_y: caption centre (use empty space such as sky); hook_y: hook box centre;
    hook2: (second, lines) a second text box that replaces the hook from that second; extra: [(second, stereo
    audio, gain)] such as wav() music; voice: (Kokoro voice, speed) instead of NARRATOR, e.g. STORYTELLER;
    cut_sfx=False: no whoosh on cuts (calm story videos)."""
    global NARRATOR
    T = sum(s.length for s in shots)
    usual, NARRATOR = NARRATOR, (voice or NARRATOR)
    starts = np.cumsum([0] + [s.length for s in shots])[:-1]
    voice_parts, cards = [], []
    for at, text, *where in lines:  # an optional third value moves that line's captions (centre y)
        v, times = tts(text)
        if at + len(v) / sound.SR > T + 0.05:
            print(f"warning: '{text}' runs past the end ({at + len(v) / sound.SR:.2f} s > {T:.2f} s)")
        voice_parts.append((at, v, 1.0))
        for group in chunks(times):
            cards.append([at + group[0][1], at + group[-1][2] + 0.35, [w for w, _, _ in group],
                          [(at + a, at + b) for _, a, b in group], where[0] if where else cap_y])
    NARRATOR = usual
    for k in range(len(cards) - 1):
        cards[k][1] = min(cards[k][1], cards[k + 1][0])
    if cards:
        cards[-1][1] = max(cards[-1][1], T)
    cache = {}

    def card_at(t):
        for a, b, words, wt, y in cards:
            if a - 0.04 <= t < b:
                lit = max([i for i, (x, _) in enumerate(wt) if x - 0.04 <= t] or [0])
                key = (tuple(words), lit)
                if key not in cache:
                    cache[key] = caption(words, lit)
                return cache[key], a, y
        return None, None, None

    hook_spr = text_box(list(hook)) if hook else None
    hook2_spr = (hook2[0], text_box(list(hook2[1]))) if hook2 else None
    tag_spr = [(name_tag(txt), x, y, a, b) for txt, x, y, a, b in tags]
    count_spr = {}

    def draw(t):
        i = int(np.searchsorted(starts, t, side="right") - 1)
        for j, s in enumerate(shots):
            if abs(j - i) > 1:
                s.unload()
        c = shots[i].frame(t - starts[i])
        if hook2_spr is not None and t >= hook2_spr[0]:
            S.put(c, hook2_spr[1], W / 2, hook_y, S.pop(t, hook2_spr[0], 0.14))
        elif hook_spr is not None and (hook_until is None or t < hook_until):
            S.put(c, hook_spr, W / 2, hook_y, S.pop(t, 0, 0.14) if t > 0.02 else 1.0)
        for spr, x, y, a, b in tag_spr:
            if a <= t < b:
                S.put(c, spr, x, y, S.pop(t, a, 0.14))
        if count:
            c0, n = count
            if c0 <= t < c0 + n:
                k = n - int(t - c0)
                if k not in count_spr:
                    count_spr[k] = caption([str(k)], 0, size=230)
                S.put(c, count_spr[k], W / 2, 640, S.pop(t, c0 + (n - k), 0.14) * (1.0 - 0.12 * ((t - c0) % 1)))
        spr, since, y = card_at(t)
        if spr is not None:
            S.put(c, spr, CAP_X, y, 0.88 + 0.12 * S.pop(t, since, 0.1) if t > 0.05 else 1.0)
        return c

    voice = sound.mix(T, voice_parts)
    bed = []
    if song:
        song = dict(song)
        gain = song.pop("gain", 0.55)
        bed.append((0, music.track(song.pop("style"), T, song.pop("drop"), **song), gain))
    for s, t0 in zip(shots, starts):
        if clip_gain:
            bed.append((t0, s.audio(), clip_gain * s.gain))
        if t0 > 0 and s.speed > 0 and cut_sfx:
            bed.append((t0, S.sfx("whoosh"), 0.2))
        if s.speed == 0:
            bed.append((t0, S.sfx("scratch"), 0.45))
        if s.hit is not None:
            bed.append((t0 + s.hit, S.sfx("boom"), 0.7))
    for name, at, gain in sfx:
        bed.append((at, S.sfx(name), gain))
    bed.extend(extra)
    if count:
        for k in range(count[1]):
            bed.append((count[0] + k, S.sfx("tick"), 0.55))
    audio = duck(voice, sound.mix(T, bed)) + voice * 1.2
    return S.render(out, T, draw, audio)


V6 = "greenline_v6_9x16_{}.mp4"
STATUES, SEESAW, MALLCOP = V6.format("reveal_statues"), V6.format("gag_seesaw"), V6.format("boss_mall_cop")
LOCKERS, CROWD, VERDE = V6.format("reveal_lockers"), V6.format("reveal_crowd"), V6.format("boss_dr_verde")
TITAN, DOMINOES, JUMPROPE = V6.format("boss_scrap_titan"), V6.format("gag_dominoes"), V6.format("gag_jumprope")
V5 = "greenline_v5_9x16_{}.mp4"
COACH, ICECREAM, RATKING = V5.format("boss_coach"), V5.format("boss_ice_cream_man"), V5.format("boss_rat_king")
MANNEQUIN, PRIZEBEAR = V5.format("reveal_mannequin"), V5.format("reveal_prizebear")
SCOUTDASH, BOWLING, TOWER = V5.format("ability_scout_dash"), V5.format("gag_bowling"), V5.format("gag_tower")
V3, V4 = "greenline_v3_9x16_{}.mp4", "greenline_v4_9x16_{}.mp4"
DISCO_WIDE, DISCO_PARTY, JESTER, BOSSOFF = (V3.format(n) for n in ("disco_wide", "disco_party", "disco_close_1", "disco_bossoff_a"))
CONGA, SCOUT, LURKER, LASTSAVE = (V4.format(n) for n in ("bug_conga", "ability_scout", "lurker", "last_save"))
DISCO_SONG = "greenline_music_disco_125_a.wav"  # the game's own disco track (125 BPM)
PARTYING = ["while they're out", "partying btw"]  # the trend's on-screen text
GLOBRO = V5.format("boss_glo_bro")
DEMO, JESTER_AB, MEDIC_AB = (V4.format(n) for n in ("ability_demolitionist", "ability_jester", "ability_medic"))

STORIES = {
    # spot-the-zombie quiz: a curiosity line, 3 seconds to look, the statue wakes up, an honest-answer question
    "58-statue-54": lambda o: story(o, [
        Shot(STATUES, 0.5, 6.0, speed=0, z0=1.0, z1=1.18, cy=1000, punch=False),
        Shot(STATUES, 1.8, 0.9, speed=1.7, z0=1.0, z1=1.1, cy=900),
        Shot(STATUES, 4.6, 1.9, speed=1.0, z0=1.15, z1=1.3, cx=560, cy=900, hit=0.55),
        Shot(STATUES, 6.5, 1.5, speed=0.8, z0=1.35, z1=1.45, cx=560, cy=860),
    ], [
        (0.05, "Only one of these statues is a zombie."),
        (2.35, "You have three seconds."),
        (7.5, "Number 54!"),
        (8.65, "Did you spot him? Be honest."),
    ], hook=["Only 1 of these statues", "is a zombie"], count=(3.45, 3), cap_y=1320,
        song=dict(style="quiz", drop=7.45, seed=58, bpm=120)),  # 120 bpm: the countdown ticks land on beats

    # freeze-frame character intro, setup, launch, a dry pause, the payback, a question
    "59-kevin-seesaw": lambda o: story(o, [
        Shot(SEESAW, 0.0, 1.4, speed=0, z0=1.55, z1=1.65, cx=260, cy=1180, punch=False),
        Shot(SEESAW, 0.0, 1.75, z0=1.25, z1=1.2, cx=450, cy=1020),
        Shot(SEESAW, 1.75, 1.55),
        Shot(SEESAW, 3.3, 1.5, z0=1.2, z1=1.2, cx=560, cy=1020),
        Shot(SEESAW, 4.8, 1.8, z0=1.0, z1=1.1, cy=1080),
        Shot(SEESAW, 6.6, 1.4, z0=1.35, z1=1.45, cx=560, cy=1080),
    ], [
        (0.1, "This is Kevin."),
        (1.45, "Kevin wanted to fly."),
        (2.6, "So Gary helped."),
        (3.5, "Kevin did not come back."),
        (5.05, "For two whole seconds."),
        (6.75, "Then came payback."),
        (8.2, "Who rides next?"),
    ], hook=["Kevin wanted to fly"], tags=[("Kevin", 140, 870, 0.15, 1.4)], cap_y=600,
        # the band joins on the launch (3.15 s), stops dead for the "two whole seconds" (crickets), drops on the landing
        song=dict(style="sneaky", drop=6.4, seed=59, bpm=music.bpm_between(3.15, 6.4, 6), accents=[-6], cut=(4.75, 6.4)),
        sfx=[("boing", 3.15, 0.6), ("scratch", 4.72, 0.4), ("fall", 5.5, 0.5), ("boing", 6.4, 0.6), ("thunk", 7.85, 0.6)]),

    # a boss "sad backstory", ending on his OFF DUTY badge and a question
    "60-mall-cop-story": lambda o: story(o, [
        Shot(MALLCOP, 1.0, 4.0, speed=0.7, z0=1.12, z1=1.0, cy=900, punch=False, hit=2.86),
        Shot(MALLCOP, 3.9, 2.1, speed=1.0, z0=1.0, z1=1.2, cx=540, cy=960),
        Shot(MALLCOP, 6.0, 2.3, speed=0.87, z0=1.0, z1=1.12, cx=540, cy=900),
    ], [
        (0.05, "He guarded the Mega Mall for twenty years."),
        (2.75, "Then the Glo got him."),
        (4.2, "Beat him, and the Glo lets go."),
        (6.5, "Who should we free next?"),
    ], hook=["The Mall Cop's sad backstory"], hook_until=5.9, sfx=[("reveal", 4.05, 0.2)],
        # sad piano, the dark turn on "the Glo got him" (2.86 s), the epic drop on "Beat him" (4.0 s)
        song=dict(style="sad", drop=4.0, seed=60, bpm=music.bpm_between(2.86, 4.0, 2), accents=[-2])),

    # ---- Dec 20 batch (v6 clips). Speed 0.03 = a still with a slow push-in and no record scratch.
    # skit: the camouflaged locker zombie, the band drops when he steps out of the row (clip 3.45 s)
    "61-locker-disguise": lambda o: story(o, [
        Shot(LOCKERS, 0.0, 2.4, speed=0.6, z0=1.0, z1=1.1, cx=480, cy=960, punch=False),
        Shot(LOCKERS, 1.44, 2.0, speed=0.6, z0=1.3, z1=1.4, cx=520, cy=820),
        Shot(LOCKERS, 2.64, 1.3, speed=0.54, z0=1.05, z1=1.0, cy=960),
        Shot(LOCKERS, 3.34, 2.6, speed=1.0, z0=1.0, z1=1.12, cy=960, hit=0.12),
        Shot(LOCKERS, 5.94, 1.4, speed=0.03, z0=1.12, z1=1.22, cy=900, punch=False),
    ], [
        (0.05, "This zombie is a master of disguise."),
        (2.45, "He's been a locker for three days."),
        (4.45, "Nobody suspects a thing."),
        (6.5, "Oh no. He saw us."),
        (8.25, "Did his disguise fool you?"),
    ], hook=["He thinks he's a locker"], hook_until=5.7, cap_y=1250,
        song=dict(style="sneaky", drop=5.82, seed=61)),

    # boss "sad backstory" (same series as 60): two stills, her fall, freed under the game's own banner
    "62-dr-verde-story": lambda o: story(o, [
        Shot(VERDE, 0.62, 2.2, speed=0.03, z0=1.0, z1=1.12, cx=540, cy=640, punch=False),
        Shot(VERDE, 0.95, 1.4, speed=0.03, z0=1.08, z1=1.18, cx=440, cy=1050),
        Shot(VERDE, 2.5, 1.4, speed=0.46, z0=1.25, z1=1.3, cx=420, cy=820, hit=0.2),
        Shot(VERDE, 3.2, 3.3, speed=0.76, z0=1.0, z1=1.18, cx=540, cy=1150),
    ], [
        (0.05, "Dr. Verde made the Glo."),
        (1.75, "Then the Glo got her too."),
        (3.8, "Beat her, and the Glo lets go."),
        (6.1, "Would you trust her with the Glo again?"),
    ], hook=["Dr. Verde's sad backstory"], hook_until=5.0, cap_y=1330, sfx=[("reveal", 5.05, 0.2)],
        # dark turn on "got her" (2.55 s), the epic drop on "Beat her" (3.8 s)
        song=dict(style="sad", drop=3.8, seed=62, bpm=music.bpm_between(2.55, 3.8, 2), accents=[-2])),

    # easy spot-it with a punchline: freeze-frame name tag on the reveal, then Dave walks up to the camera
    "63-dave-crowd": lambda o: story(o, [
        Shot(CROWD, 0.0, 3.0, speed=0.8, z0=1.0, z1=1.08, cy=960, punch=False),
        Shot(CROWD, 2.4, 1.6, speed=0, z0=1.45, z1=1.6, cx=820, cy=950),
        Shot(CROWD, 2.4, 2.0, speed=1.2, cy=960),
        Shot(CROWD, 4.8, 3.15, speed=1.0, z0=1.0, z1=1.1, cy=1000),
    ], [
        (0.05, "One of these four is a zombie."),
        (3.05, "It's Dave. It's always Dave."),
        (5.3, "His friends left him."),
        (7.0, "Dave just wants a hug."),
        (8.55, "Would you hug Dave?"),
    ], hook=["1 of these 4 is a zombie"], hook_until=3.0, tags=[("Dave", 760, 520, 3.05, 4.6)], cap_y=1330,
        song=dict(style="quiz", drop=3.0, seed=63, bpm=120)),

    # boss backstory: a still, the Titan swinging, then the pieces on the floor after the game's flash
    "64-scrap-titan-story": lambda o: story(o, [
        Shot(TITAN, 0.6, 2.6, speed=0.03, z0=1.0, z1=1.15, cx=540, cy=760, punch=False),
        Shot(TITAN, 0.95, 1.5, speed=0.73, z0=1.1, z1=1.2, cx=420, cy=900),
        Shot(TITAN, 3.17, 4.2, speed=0.6, z0=1.0, z1=1.12, cy=1000),
    ], [
        (0.05, "The Glo Reactor built a giant out of junk."),
        (2.6, "Meet the Scrap Titan."),
        (4.2, "Beat him, and he falls to pieces."),
        (6.3, "What should the reactor build next?"),
    ], hook=["Why the Scrap Titan", "falls apart"], hook_until=4.1, sfx=[("reveal", 4.15, 0.2)],
        song=dict(style="phonk", drop=4.15, seed=64)),

    # skit: the line gets stuck, Big Mike pushes, they bounce back, Steve doesn't (music stops for him)
    "65-zombie-dominoes": lambda o: story(o, [
        Shot(DOMINOES, 0.2, 2.0, speed=0.8, z0=1.3, z1=1.35, cx=470, cy=940, punch=False),
        Shot(DOMINOES, 2.0, 1.5, speed=1.0, z0=1.35, z1=1.45, cx=470, cy=960),
        Shot(DOMINOES, 4.1, 1.7, speed=0.7, z0=1.3, z1=1.3, cx=520, cy=960),
        Shot(DOMINOES, 5.29, 1.8, speed=0.45, z0=1.45, z1=1.55, cx=330, cy=1000, hit=0.69),
        Shot(DOMINOES, 6.3, 2.7, speed=0.55, z0=1.3, z1=1.38, cx=415, cy=960),
    ], [
        (0.05, "Zombie dominoes. Take one."),
        (2.1, "They got stuck."),
        (3.55, "So Big Mike pushed."),
        (4.75, "Everyone bounced back."),
        (6.2, "Except Steve."),
        (7.6, "Is Steve okay? Wrong answers only."),
    ], hook=["Zombie dominoes"], tags=[("Steve", 160, 930, 7.0, 8.4)], cap_y=560,
        sfx=[("boing", 4.64, 0.5), ("fall", 5.45, 0.45), ("thunk", 5.89, 0.6)],
        song=dict(style="chip", drop=3.64, seed=65, bpm=music.bpm_between(3.64, 5.89, 6, near=150), cut=(5.89, 7.45))),

    # skit: one jump from a hundred, slow-mo trip, the music stops, "back to zero"
    "66-ron-jump-rope": lambda o: story(o, [
        Shot(JUMPROPE, 0.0, 2.4, speed=1.0, z0=1.25, z1=1.3, cx=540, cy=900, punch=False),
        Shot(JUMPROPE, 2.4, 1.8, speed=1.0, z0=1.3, z1=1.4, cx=560, cy=940),
        Shot(JUMPROPE, 4.2, 1.4, speed=1.0, z0=1.4, z1=1.5, cx=560, cy=960),
        Shot(JUMPROPE, 5.6, 2.0, speed=0.4, z0=1.5, z1=1.6, cx=560, cy=980, hit=1.2),
        Shot(JUMPROPE, 6.4, 2.0, speed=0.6, z0=1.25, z1=1.2, cx=540, cy=900),
    ], [
        (0.05, "This is Ron. Jump rope champion."),
        (2.4, "Ninety-nine jumps in a row."),
        (4.2, "One more for a hundred."),
        (7.1, "Back to zero."),
        (8.3, "Should Ron try again?"),
    ], hook=["Ron needs 1 more jump"], hook_until=5.6, tags=[("Ron", 580, 800, 0.1, 2.4)], cap_y=560,
        sfx=[("fall", 6.45, 0.3)],
        song=dict(style="quiz", drop=2.4, seed=66, bpm=music.bpm_between(2.4, 6.8, 9, near=120), cut=(6.8, 8.2))),

    # ---- Dec 27 batch. No new Mac clips yet, so: the v5 Coach clip (never posted) plus story-style re-tells of
    # v5 clips that posted in the old style (45 mannequin, 47 prize bear, 49 Rat King, 54 Ice Cream Man).
    # v5 boss clips: close-up 0.3-0.7 s, the fall 0.75-3.1, game flash 3.17, freed (small, far) 3.25-5.7, badge after 5.8.
    "67-coach-story": lambda o: story(o, [
        Shot(COACH, 0.6, 2.4, speed=0.03, z0=1.0, z1=1.12, cx=540, cy=700, punch=False),
        Shot(COACH, 0.8, 2.3, speed=1.0, z0=1.05, z1=1.15, cy=900),
        Shot(COACH, 3.2, 3.9, speed=0.635, z0=1.5, z1=1.6, cx=560, cy=1080),
    ], [
        (0.05, "The Coach never missed a single game."),
        (2.4, "Then the Glo leak reached the stadium."),
        (4.75, "Beat him, and the Glo lets go."),
        (6.8, "What sport should he coach next?"),
    ], hook=["The Coach's sad backstory"], hook_until=4.7, cap_y=1330, sfx=[("reveal", 4.8, 0.2)],
        song=dict(style="sad", drop=4.75, seed=67, bpm=music.bpm_between(2.4, 4.75, 4), accents=[-4])),

    # the 58 formula (best watch time): freeze, 3-second countdown, the one that steps out, close-up reveal
    "68-mannequin-quiz": lambda o: story(o, [
        Shot(MANNEQUIN, 0.8, 6.0, speed=0, z0=1.0, z1=1.18, cy=960, punch=False),
        Shot(MANNEQUIN, 2.75, 1.4, speed=1.0, z0=1.0, z1=1.1, cy=960),
        Shot(MANNEQUIN, 5.25, 3.0, speed=0.77, z0=1.0, z1=1.1, cy=900, hit=0.05),
    ], [
        (0.05, "Only one of these mannequins is a zombie."),
        (2.35, "You have three seconds."),
        (7.55, "The crack gave him away."),
        (9.1, "Did you get it in time?"),
    ], hook=["Only 1 of these mannequins", "is a zombie"], count=(3.45, 3), cap_y=1320,
        song=dict(style="quiz", drop=7.45, seed=68, bpm=120)),

    "69-ice-cream-man-story": lambda o: story(o, [
        Shot(ICECREAM, 0.6, 2.2, speed=0.03, z0=1.0, z1=1.12, cx=540, cy=720, punch=False),
        Shot(ICECREAM, 0.8, 1.9, speed=1.0, z0=1.05, z1=1.15, cy=900),
        Shot(ICECREAM, 3.2, 4.1, speed=0.61, z0=1.5, z1=1.6, cx=560, cy=1040),
    ], [
        (0.05, "Every kid on the street knew his song."),
        (2.2, "Then the Glo changed his tune."),
        (4.2, "Beat him, and the Glo lets go."),
        (6.3, "What's your favorite ice cream?"),
    ], hook=["The Ice Cream Man's", "sad backstory"], hook_until=4.1, cap_y=1330, sfx=[("reveal", 4.2, 0.2)],
        song=dict(style="sad", drop=4.15, seed=69, bpm=music.bpm_between(2.2, 4.15, 3), accents=[-3])),

    # test format "story-pov": a POV hook box, a freeze on the bear while we hear his name, then he walks toward you
    "70-pov-prize-bear": lambda o: story(o, [
        Shot(PRIZEBEAR, 0.3, 3.6, speed=1.0, z0=1.0, z1=1.05, cy=960, punch=False),
        Shot(PRIZEBEAR, 5.0, 1.6, speed=0, z0=1.5, z1=1.6, cx=540, cy=1000),
        Shot(PRIZEBEAR, 5.0, 4.3, speed=0.49, z0=1.0, z1=1.08, cy=1000, hit=1.0),
    ], [
        (0.05, "You finally won the giant bear at Glo-Land."),
        (2.6, "You pick the cutest one."),
        (3.7, "His name is Mr. Snuggles."),
        (6.3, "Mr. Snuggles has other plans."),
        (7.9, "Would you still take him home?"),
    ], hook=["POV: you won the giant bear"], hook_until=5.2, cap_y=560,  # no name tag: it would sit on the caption, and the narrator says his name
        song=dict(style="chip", drop=6.2, seed=70)),

    "71-rat-king-story": lambda o: story(o, [
        Shot(RATKING, 0.6, 2.2, speed=0.03, z0=1.0, z1=1.12, cx=540, cy=680, punch=False),
        Shot(RATKING, 1.0, 2.1, speed=1.0, z0=1.0, z1=1.1, cy=900),
        Shot(RATKING, 3.2, 3.9, speed=0.64, z0=1.6, z1=1.7, cx=560, cy=1024),
    ], [
        (0.05, "Deep under the city lives the Rat King."),
        (2.25, "The Glo made him a king."),
        (4.35, "Beat him, and he's just a guy again."),
        (6.35, "Would you rather be a king or a rat?"),
    ], hook=["How the Rat King", "got his crown"], hook_until=4.3, cap_y=1330, sfx=[("reveal", 4.4, 0.2)],
        song=dict(style="phonk", drop=4.35, seed=71)),

    # TREND "In this town, everybody goes out partying. Everybody except me." (Dec 30, Logan asked for the
    # trending formats): the rule, three escalating examples, a record stop on "except me", "huss" grind, flat payoff
    "72-in-this-town-party": lambda o: story(o, [
        Shot(DISCO_WIDE, 4.0, 2.55, z0=1.0, z1=1.08, cy=1100, gain=0),
        Shot(JESTER, 0.6, 1.1, z0=1.05, z1=1.12, gain=0),
        Shot(BOSSOFF, 8.3, 1.15, z0=1.36, z1=1.42, cy=1160, gain=0),
        Shot(BOSSOFF, 12.3, 1.5, z0=1.36, z1=1.42, cy=1160, gain=0),
        Shot(DISCO_PARTY, 15.0, 0.85, z0=1.0, z1=1.06, gain=0),
        Shot(SCOUT, 4.2, 1.15, z0=1.0, z1=1.05, gain=0.6),
        Shot(SCOUTDASH, 2.8, 4.6, z0=1.0, z1=1.12, gain=0.5),
    ], [
        (0.05, "In this town, everybody goes out partying."),
        (2.6, "The clown parties."),
        (3.7, "Glo-Bro parties."),
        (4.85, "Even the Rat King parties."),
        (6.35, "Everybody..."),
        (7.2, "except me."),
        (8.35, "Huss."), (9.273, "Huss."), (10.196, "Huss."),
        (11.0, "Somebody has to stop the Glo."),
    ], hook=["in this town..."], hook_until=7.15, cap_y=700,
        extra=[(0, wav(DISCO_SONG, 11.06, 7.15), 0.5)],  # from 11 s: the track's intro is quiet
        sfx=[("scratch", 7.15, 0.5)] + breaths(8.35, 12.9, 0.923, drop=8.35, gain=0.25),
        song=dict(style="phonk", drop=8.35, seed=72, bpm=130, mute=(0, 8.32))),

    # TREND "while they're out partying btw": one take of serious grinding, the text all the way, breathing on the beat
    "73-partying-btw-medic": lambda o: story(o, [
        Shot(LASTSAVE, 0.0, 5.4, punch=False, hit=2.55),
        Shot(LASTSAVE, 5.4, 2.6, punch=False, hit=1.85),
    ], [], hook=PARTYING, clip_gain=0.5,
        sfx=breaths(0.3, 8.0, 60 / 112, drop=2.55, gain=0.75),
        song=dict(style="chip", drop=2.55, seed=73, bpm=112, gain=0.4)),

    "74-in-this-town-zombies": lambda o: story(o, [
        Shot(SCOUTDASH, 0.0, 2.55, z0=1.0, z1=1.1),
        Shot(COACH, 0.62, 0.85, speed=0.03, z0=1.0, z1=1.08, cy=700),
        Shot(MALLCOP, 0.82, 0.95, speed=0.03, z0=1.0, z1=1.08, cy=700),
        Shot(ICECREAM, 0.62, 1.35, speed=0.03, z0=1.0, z1=1.1, cy=720),
        Shot(SCOUTDASH, 1.6, 0.85, z0=1.1, z1=1.16),
        Shot(LURKER, 0.0, 1.15, z0=1.0, z1=1.05, gain=0.6),
        Shot(LURKER, 1.2, 3.0, z0=1.0, z1=1.1, gain=0.5),
        Shot(COACH, 3.2, 2.2, speed=0.8, z0=1.5, z1=1.6, cx=560, cy=1080),
    ], [
        (0.05, "In this town, everybody turned into a zombie."),
        (2.6, "The coach.", 1560),
        (3.45, "The mall cop.", 1560),
        (4.4, "Even the ice cream man.", 1560),
        (5.75, "Everybody..."),
        (6.6, "except me."),
        (7.75, "Huss."), (8.75, "Huss."), (9.75, "Huss."),
        (10.4, "So I'm freeing every single one.", 1400),
    ], hook=["in this town..."], hook_until=6.55, cap_y=700,
        sfx=[("scratch", 6.55, 0.5), ("reveal", 10.75, 0.2)] + breaths(7.75, 10.4, 1.0, drop=7.75, gain=0.25),
        song=dict(style="sad", drop=7.75, seed=74, bpm=120, mute=(6.55, 7.72))),

    "75-partying-btw-tower": lambda o: story(o, [
        Shot(TOWER, 0.2, 6.0, z0=1.25, cx=520, cy=760, punch=False),
    ], [], hook=PARTYING, hook_y=240, hook2=(4.05, ["ahhh almost almost"]), clip_gain=0.5,
        sfx=[("fall", 4.05, 0.3), ("ding", 5.05, 0.25)] + breaths(0.3, 4.05, 0.5, drop=5.05, gain=0.75)
        + breaths(5.05, 6.2, 0.5, drop=5.05, gain=0.75),
        song=dict(style="quiz", drop=5.05, seed=75, bpm=120, gain=0.4)),

    "76-in-this-town-bowling": lambda o: story(o, [
        Shot(CONGA, 0.0, 2.35, z0=1.0, z1=1.06),
        Shot(CONGA, 3.0, 1.45, z0=1.3, z1=1.36, cy=1350),
        Shot(CONGA, 5.2, 0.8, z0=1.0, z1=1.05),
        Shot(BOWLING, 0.0, 0.95, z0=1.0, z1=1.04, gain=0.6),
        Shot(BOWLING, 0.95, 2.75, z0=1.04, z1=1.1, punch=False, hit=1.2),
    ], [
        (0.05, "In this town, everybody does the conga."),
        (2.4, "Every. Single. Zombie."),
        (3.85, "Everybody..."),
        (4.65, "except me."),
        (5.6, "Huss."),
        (7.15, "Strike."),
    ], hook=["in this town..."], hook_until=4.6, cap_y=600,
        sfx=[("scratch", 4.6, 0.5)],
        song=dict(style="sneaky", drop=6.75, seed=76, mute=(4.6, 6.72))),

    "77-partying-btw-night-run": lambda o: story(o, [
        Shot(SCOUT, 0.0, 1.1, punch=False),
        Shot(SCOUT, 3.7, 4.3, punch=False),
    ], [], hook=PARTYING, clip_gain=0.5,
        sfx=breaths(0.3, 5.4, 60 / 130, drop=1.1, gain=0.7),
        song=dict(style="phonk", drop=1.1, seed=77, bpm=130, gain=0.4)),

    # Dec 31: Logan wants them copied closer ("same voice and style"). The original "In this town" is a Roblox
    # story: one calm, flat young guy's voice telling it over a chill lo-fi beat, "huss, huss, huss" as he
    # practises alone, no title box, no sound effects. These copy that shape with GREENLINE's story.
    "78-in-this-town-story": lambda o: story(o, [
        Shot(DISCO_WIDE, 4.0, 2.8, z0=1.0, z1=1.06, cy=1100, punch=False, gain=0),
        Shot(SCOUT, 4.2, 1.05, punch=False, gain=0.4),
        Shot(DEMO, 0.6, 1.4, punch=False, gain=0.5),
        Shot(DISCO_PARTY, 15.0, 3.2, z0=1.0, z1=1.06, punch=False, gain=0),
        Shot(JESTER, 0.6, 1.3, z0=1.0, z1=1.05, punch=False, gain=0),
        Shot(CONGA, 0.0, 0.9, punch=False, gain=0),
        Shot(BOSSOFF, 12.0, 2.25, z0=1.42, z1=1.48, cy=1220, punch=False, gain=0),
        Shot(BOSSOFF, 8.3, 1.4, z0=1.42, z1=1.48, cy=1220, punch=False, gain=0),
        Shot(DISCO_WIDE, 10.0, 1.8, z0=1.0, z1=1.06, cy=1100, punch=False, gain=0),
        Shot(GLOBRO, 2.6, 1.9, speed=0.55, punch=False, gain=0.4),  # green beam ~3.25, banner from ~3.7
        Shot(SCOUTDASH, 0.0, 3.1, z0=1.0, z1=1.08, punch=False, gain=0.4),
        Shot(LURKER, 0.0, 1.6, punch=False, gain=0.4),
        Shot(MEDIC_AB, 2.6, 1.4, punch=False, gain=0.5),
        Shot(LASTSAVE, 5.6, 2.7, punch=False, gain=0.5),
    ], [
        (0.10, "In this town, everybody goes out partying."),
        (2.85, "Except me."),
        (3.85, "Huss, huss, huss."),
        (5.25, "You see, every single night, there's a party somewhere."),
        (8.45, "Disco parties. Conga lines. Even a dance-off for the Rat King."),
        (12.9, "Nobody here trains for anything. Why would they?"),
        (16.1, "Then one night, the Glo leaked."),
        (18.0, "And everybody who was partying turned into a zombie."),
        (21.1, "Everybody except me."),
        (22.7, "Huss, huss, huss."),
        (24.1, "Guess all that practice paid off."),
    ], cap_y=760, voice=STORYTELLER, cut_sfx=False, clip_gain=0.5,
        song=dict(style="lofi", drop=0.1, seed=78, bpm=80, gain=0.5)),

    # "while they're out partying btw", closer to the original: only the text and heavy rhythmic breathing,
    # no music, no sound effects (the zombies' own sounds stay quiet underneath)
    "79-partying-btw-tower": lambda o: story(o, [
        Shot(TOWER, 0.2, 6.0, z0=1.25, cx=520, cy=760, punch=False),
    ], [], hook=PARTYING, hook_y=240, hook2=(4.05, ["ahhh almost almost"]), clip_gain=0.35, cut_sfx=False,
        extra=[(0, sound.breathing(6.0, 0.15, 4.1, 0.9, seed=79), 1.0),
               (0, sound.breathing(6.0, 5.05, 6.0, 0.9, seed=179), 1.0)]),

    "80-in-this-town-zombie-story": lambda o: story(o, [
        Shot(SCOUTDASH, 0.0, 3.0, z0=1.0, z1=1.08, punch=False, gain=0.4),
        Shot(SCOUT, 4.2, 1.0, punch=False, gain=0.4),
        Shot(JESTER_AB, 0.8, 1.4, punch=False, gain=0.5),
        Shot(GLOBRO, 1.6, 3.2, speed=0.6, punch=False, gain=0.3),
        Shot(COACH, 0.62, 1.15, speed=0.03, z0=1.0, z1=1.08, cy=700, punch=False),
        Shot(MALLCOP, 0.82, 1.4, speed=0.03, z0=1.0, z1=1.08, cy=700, punch=False),
        Shot(ICECREAM, 0.62, 3.1, speed=0.03, z0=1.0, z1=1.15, cy=720, punch=False),
        Shot(LURKER, 0.0, 2.0, punch=False, gain=0.4),
        Shot(LASTSAVE, 0.0, 1.7, punch=False, gain=0.4),
        Shot(DEMO, 0.6, 1.35, punch=False, gain=0.5),
        Shot(COACH, 2.1, 2.6, speed=0.55, z0=1.2, z1=1.3, cx=540, cy=1000, punch=False, gain=0.4),  # freed beam 3.25
    ], [
        (0.10, "In this town, everybody turned into a zombie."),
        (3.1, "Except me."),
        (4.1, "Huss, huss, huss."),
        (5.5, "You see, it all started with one little Glo leak."),
        (8.65, "First, the Coach.", 1560),
        (9.8, "Then the Mall Cop.", 1560),
        (11.15, "Then even the Ice Cream Man stopped playing his song.", 1560),
        (14.25, "Now every night, it's just me."),
        (16.25, "And about a thousand of them."),
        (17.95, "Huss, huss, huss."),
        (19.3, "Somebody has to free this town.", 1400),
    ], cap_y=760, voice=STORYTELLER, cut_sfx=False, clip_gain=0.5,
        song=dict(style="lofi", drop=0.1, seed=80, bpm=78, gain=0.5)),

    "81-partying-btw-night-run": lambda o: story(o, [
        Shot(SCOUT, 0.0, 1.1, punch=False),
        Shot(SCOUT, 3.7, 4.3, punch=False),
    ], [], hook=PARTYING, clip_gain=0.35, cut_sfx=False,
        extra=[(0, sound.breathing(5.4, 0.1, 5.4, 0.8, seed=81), 1.0)]),
}


def main():
    out_dir, *only = sys.argv[1:]
    os.makedirs(out_dir, exist_ok=True)
    for name, make in STORIES.items():
        if only and name not in only:
            continue
        print("made", make(os.path.join(out_dir, name + ".mp4")), flush=True)


if __name__ == "__main__":
    main()
