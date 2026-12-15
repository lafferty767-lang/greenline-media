#!/usr/bin/env python3
"""Story shorts for GREENLINE: a voice, word-by-word captions, zooms and fast cuts (1080x1920, 30 fps).

Usage: python3 tools/story.py OUT_DIR [name ...]

Why this style (Dec 15, 2026): our 6-8 s text-on-gameplay videos stall at 100-450 views. The indie
game videos that took off had a voice explaining what is happening, a hook in the first second,
faster edits (shorter shots, sped-up footage) and something to comment on. So every story short has:

  hook       a headline on the first frame and a voice line starting at 0 s
  voice      a narrator and/or characters, made on this machine with the free Kokoro voice model
             (Apache 2.0, kokoro-onnx). Nothing is sampled from anyone else.
  captions   2-3 words at a time, the spoken word lit up, inside the TikTok/Reels safe zone
             (y 300-1400, clear of the right-hand buttons) so the app's own text never covers them
  edit       per-shot speed, zoom from/to, a punch-in on each cut, shake and flash on the big moment
  sound      the clip's own sound and a quiet beat, both turned down while someone talks

The voice model files live in ~/.cache/kokoro (KOKORO_DIR). Get them once with:
  pip install kokoro-onnx soundfile
  curl -L -o ~/.cache/kokoro/kokoro-v1.0.int8.onnx \\
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx
  curl -L -o ~/.cache/kokoro/voices-v1.0.bin \\
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin
"""

import hashlib
import os
import re
import subprocess
import sys

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import shorts as S  # noqa: E402
import sound  # noqa: E402

W, H, FPS = S.W, S.H, S.FPS
KOKORO_DIR = os.environ.get("KOKORO_DIR", os.path.expanduser("~/.cache/kokoro"))
VOICE_CACHE = os.path.expanduser("~/.cache/greenline-voice")

# who: (Kokoro voice, speaking speed, pitch). Pitch above 1 makes a small, quick voice; below 1 a big, slow one.
CAST = {
    "narrator": ("bm_george", 1.12, 1.0),
    "kid": ("am_puck", 1.05, 1.32),     # a small zombie (Kevin)
    "big": ("am_onyx", 1.0, 0.82),      # a big zombie
    "boss": ("am_fenrir", 1.0, 0.9),
}
COLORS = {"narrator": S.WHITE, "kid": S.GREEN, "big": (255, 178, 64, 255), "boss": (255, 178, 64, 255)}
CAP_X, CAP_Y, CAP_W = 510, 1215, 840  # caption centre and width: inside the safe zone, clear of the right-hand buttons
HEAD_Y = 330                      # headline centre: below the app's top tabs
YELLOW = (255, 226, 74, 255)

_tts = None


def tts(text, who):
    """Speech for one line as stereo float32 at sound.SR, cached on disk."""
    voice, speed, pitch = CAST[who]
    os.makedirs(VOICE_CACHE, exist_ok=True)
    key = hashlib.sha1(f"{voice}|{speed}|{pitch}|{text}".encode()).hexdigest()[:16]
    path = os.path.join(VOICE_CACHE, key + ".wav")
    if not os.path.exists(path):
        global _tts
        if _tts is None:
            from kokoro_onnx import Kokoro
            _tts = Kokoro(os.path.join(KOKORO_DIR, "kokoro-v1.0.int8.onnx"), os.path.join(KOKORO_DIR, "voices-v1.0.bin"))
        import soundfile as sf
        samples, sr = _tts.create(text, voice=voice, speed=speed, lang="en-us")
        raw = path + ".raw.wav"
        sf.write(raw, samples, sr)
        af = f"asetrate={int(sr * pitch)},aresample={sound.SR}" if pitch != 1 else f"aresample={sound.SR}"
        # trim the model's silence at both ends so the words land where the timeline says
        af += ",silenceremove=start_periods=1:start_threshold=-45dB,areverse,silenceremove=start_periods=1:start_threshold=-45dB,areverse"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", raw, "-af", af, "-ac", "2", path], check=True)
        os.remove(raw)
    out = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "f32le", "-ac", "2", "-ar", str(sound.SR), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(out, np.float32).reshape(-1, 2)


def syllables(word):
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and n > 1 and not w.endswith("le"):
        n -= 1
    return max(1, n) + (1 if re.search(r"\d", word) else 0)


def word_times(text, seconds):
    """Spread a line's words over its audio by syllables (punctuation adds a short pause)."""
    words = text.split()
    weights = [syllables(w) + (0.8 if w[-1] in ".,!?" else 0) for w in words]
    total = sum(weights)
    t, times = 0.0, []
    for w, k in zip(words, weights):
        d = seconds * k / total
        times.append((w, t, t + d))
        t += d
    return times


def chunks(times, most=3):
    """Group words into caption cards of up to `most` words, breaking after punctuation."""
    out, cur = [], []
    for item in times:
        cur.append(item)
        if len(cur) == most or item[0][-1] in ".,!?":
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def caption_card(words, lit, color, size=92):
    """One caption card: the words side by side, the spoken one in yellow and a little bigger."""
    sprites = []
    for i, w in enumerate(words):
        txt = w.upper()
        sprites.append(S.label(txt, size + (8 if i == lit else 0), YELLOW if i == lit else color, max_w=CAP_W))
    gap, pad = 22, 34
    width = sum(sp.width - 2 * pad for sp in sprites) + gap * (len(sprites) - 1)
    scale = min(1.0, CAP_W / max(1, width))
    hgt = max(sp.height for sp in sprites)
    card = Image.new("RGBA", (int(width + 2 * pad), hgt))
    x = pad
    for sp in sprites:
        card.alpha_composite(sp, (int(x - pad), (hgt - sp.height) // 2))
        x += sp.width - 2 * pad + gap
    if scale < 1:
        card = card.resize((int(card.width * scale), int(card.height * scale)), Image.LANCZOS)
    return card


class Shot:
    """A piece of a clip: src from clip second s0 for `length` output seconds at `speed`, zooming z0 -> z1
    around (cx, cy) in clip pixels. punch: a quick push-in on the cut; hit: output second of a big moment
    (flash + shake + boom); wide: show a 16:9 clip whole."""

    def __init__(self, src, s0, length, speed=1.0, z0=1.0, z1=None, cx=540, cy=960, punch=True, hit=None, wide=False,
                 gain=1.0):
        self.src, self.s0, self.length, self.speed = src, s0, length, speed
        self.z0, self.z1 = z0, (z0 if z1 is None else z1)
        self.cx, self.cy, self.punch, self.hit, self.wide, self.gain = cx, cy, punch, hit, wide, gain
        self.frames = None

    def load(self):
        if self.frames is None:
            box, size = ((0, 0, 1920, 1080), (W, S.WIDE_H)) if self.wide else ((0, 0, 1080, 1920), (W, H))
            self.frames = S.Clip(self.src, self.s0, self.s0 + self.length * self.speed + 0.15, box, size, fps=FPS)
        return self.frames

    def unload(self):
        self.frames = None

    def frame(self, u):
        """Output frame at u seconds into the shot."""
        img = self.load().at(u * self.speed)
        if self.wide:
            img = S.wide_canvas(img)
        k = u / max(1e-6, self.length)
        z = self.z0 + (self.z1 - self.z0) * S.smooth(k)
        if self.punch:
            z *= 1 + 0.07 * S.decay(u, 0, 0.25)
        dx = dy = 0.0
        if self.hit is not None and u >= self.hit:
            a = 26 * S.decay(u, self.hit, 0.35)
            dx, dy = a * np.sin(u * 91), a * np.cos(u * 77)
            z *= 1 + 0.06 * S.decay(u, self.hit, 0.4)
        if z > 1.001 or dx or dy:
            cw, ch = W / z, H / z
            x = min(max(self.cx - cw / 2 + dx, 0), W - cw)
            y = min(max(self.cy - ch / 2 + dy, 0), H - ch)
            img = img.resize((W, H), Image.BILINEAR, box=(x, y, x + cw, y + ch))
        if self.hit is not None and u >= self.hit:
            img = S.flash(img, 0.75 * S.decay(u, self.hit, 0.18))
        return img

    def audio(self):
        path = os.path.join(S.ROOT, self.src)
        af = f"aresample={sound.SR}"
        if self.speed != 1:  # atempo takes 0.5-2.0 per step, so chain it for slower or faster
            k, steps = self.speed, []
            while k < 0.5 or k > 2.0:
                steps.append(0.5 if k < 0.5 else 2.0)
                k /= steps[-1]
            af = ",".join(f"atempo={x:.4f}" for x in steps + [k]) + "," + af
        raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{self.s0:.3f}", "-t", f"{self.length * self.speed:.3f}",
                              "-i", path, "-vn", "-af", af, "-ac", "2", "-f", "f32le", "-"], capture_output=True, check=True).stdout
        return S.faded(np.frombuffer(raw, np.float32).reshape(-1, 2))


def duck(voice, others, depth=0.3):
    """Gain curve for the other sounds: down to `depth` while the voice talks, with soft edges."""
    lvl = np.abs(voice).max(axis=1)
    win = int(0.12 * sound.SR)
    talk = np.convolve((lvl > 0.02).astype(np.float32), np.ones(win, np.float32) / win, mode="same")
    talk = np.clip(talk * 3, 0, 1)
    return others * (1 - (1 - depth) * talk)[:, None]


def story(out, shots, lines, head=(), count=None, beat=("quiz", 0.22), clip_gain=0.65, sfx=(), cap_y=CAP_Y):
    """shots: [Shot]; lines: [(output second, who, text)]; head: headline lines [(text, size, color)] shown all the
    way through; count: (start s, n) shows n, n-1 ... 1 a second apart above the action; sfx: [(name, second, gain)];
    cap_y: caption centre (put it where the clip has empty space, e.g. the sky)."""
    T = sum(s.length for s in shots)
    starts = np.cumsum([0] + [s.length for s in shots])[:-1]
    # voice track and caption cards
    voice_parts, cards = [], []
    for at, who, text in lines:
        v = tts(text, who)
        voice_parts.append((at, v, 1.0))
        for group in chunks(word_times(text, len(v) / sound.SR)):
            cards.append((at + group[0][1], at + group[-1][2], who, [w for w, _, _ in group],
                          [(at + a, at + b) for _, a, b in group]))
    for k in range(len(cards) - 1):  # hold each card until the next one, unless there is a long gap
        a, b, who, words, wt = cards[k]
        nxt = cards[k + 1][0]
        cards[k] = (a, min(nxt, b + 0.6), who, words, wt)
    if cards:
        a, b, who, words, wt = cards[-1]
        cards[-1] = (a, max(b + 0.6, T), who, words, wt)
    card_cache = {}

    def card_at(t):
        for a, b, who, words, wt in cards:
            if a - 0.03 <= t < b:
                lit = next((i for i, (x, y) in enumerate(wt) if x - 0.03 <= t < y), -1)
                key = (tuple(words), lit, who)
                if key not in card_cache:
                    card_cache[key] = caption_card(words, lit, COLORS[who])
                return card_cache[key], a
        return None, None

    head_spr = [S.label(txt, size, col, glow=S.GLOW_G if col == S.GREEN else None, max_w=W - 140) for txt, size, col in head]
    count_spr = {}

    def draw(t):
        i = int(np.searchsorted(starts, t, side="right") - 1)
        for j, s in enumerate(shots):
            if abs(j - i) > 1:
                s.unload()
        c = shots[i].frame(t - starts[i])
        if head_spr:
            hh = sum(sp.height - 60 for sp in head_spr)
            y = HEAD_Y - hh / 2
            plate = Image.new("RGBA", (W, H))
            from PIL import ImageDraw
            ImageDraw.Draw(plate).rounded_rectangle((70, y - 24, W - 70, y + hh + 24), radius=28, fill=(6, 10, 14, 185))
            c.alpha_composite(plate)
            for sp in head_spr:
                h = sp.height - 60
                S.put(c, sp, W / 2, y + h / 2)
                y += h
        if count:
            c0, n = count
            if c0 <= t < c0 + n:
                k = n - int(t - c0)
                if k not in count_spr:
                    count_spr[k] = S.label(str(k), 200, S.WHITE, glow=S.GLOW_G)
                S.put(c, count_spr[k], W / 2, 610, S.pop(t, c0 + (n - k), 0.16) * (1.0 - 0.15 * ((t - c0) % 1)))
        spr, since = card_at(t)
        if spr is not None:
            S.put(c, spr, CAP_X, cap_y, S.pop(t, since, 0.12) if t > 0.05 else 1.0)
        return c

    voice = sound.mix(T, voice_parts)
    bed = []
    if beat:
        bed.append((0, sound.beat(T, style=beat[0], drop=beat[2] if len(beat) > 2 else None), beat[1]))
    for s, t0 in zip(shots, starts):
        if clip_gain:
            bed.append((t0, s.audio(), clip_gain * s.gain))
        if t0 > 0:
            bed.append((t0, S.sfx("whoosh"), 0.22))
        if s.hit is not None:
            bed.append((t0 + s.hit, S.sfx("boom"), 0.7))
    for name, at, gain in sfx:
        bed.append((at, S.sfx(name), gain))
    if count:
        for k in range(count[1]):
            bed.append((count[0] + k, S.sfx("tick"), 0.5))
    audio = duck(voice, sound.mix(T, bed)) + voice * 1.15
    return S.render(out, T, draw, audio)


V6 = "greenline_v6_9x16_{}.mp4"

STORIES = {
    # spot-the-zombie quiz with a countdown, then the statue wakes up
    "58-statue-54": lambda o: story(o, [
        Shot(V6.format("reveal_statues"), 0.0, 3.0, speed=0.6, z0=1.0, z1=1.12, cy=900, punch=False),
        Shot(V6.format("reveal_statues"), 1.8, 1.1, speed=1.6, z0=1.0, z1=1.1, cy=900),
        Shot(V6.format("reveal_statues"), 4.4, 2.2, speed=1.0, z0=1.15, z1=1.3, cx=560, cy=900, hit=0.75),
        Shot(V6.format("reveal_statues"), 6.6, 1.4, speed=0.8, z0=1.35, z1=1.45, cx=560, cy=860),
    ], [
        (0.05, "narrator", "One of these statues isn't stone."),
        (2.2, "narrator", "Can you spot it?"),
        (4.85, "narrator", "Number 54!"),
        (6.25, "narrator", "Did you get it?"),
    ], head=[("ONE STATUE", 74, S.WHITE), ("IS A ZOMBIE", 84, S.GREEN)], count=(1.0, 3), beat=("quiz", 0.2, 4.1)),

    # a slapstick skit with two zombie voices and a narrator
    "59-kevin-seesaw": lambda o: story(o, [
        Shot(V6.format("gag_seesaw"), 0.0, 1.75, z0=1.3, z1=1.2, cx=450, cy=1020, punch=False),
        Shot(V6.format("gag_seesaw"), 1.75, 1.55, z0=1.0, z1=1.0),
        Shot(V6.format("gag_seesaw"), 3.3, 1.5, z0=1.2, z1=1.2, cx=560, cy=1020),
        Shot(V6.format("gag_seesaw"), 4.8, 1.8, z0=1.0, z1=1.1, cy=1080),
        Shot(V6.format("gag_seesaw"), 6.6, 1.4, z0=1.35, z1=1.45, cx=560, cy=1080),
    ], [
        (0.05, "kid", "Okay! I'm ready!"),
        (1.05, "big", "Here I come!"),
        (2.05, "kid", "Wheeeee!"),
        (3.35, "narrator", "Kevin did not come back."),
        (4.95, "big", "Whoa whoa whoa!"),
        (6.75, "kid", "Now we're even."),
    ], head=[("KEVIN VS", 74, S.WHITE), ("THE SEESAW", 84, S.GREEN)], beat=("hype", 0.16), cap_y=600,
        sfx=[("boing", 1.75, 0.6), ("fall", 4.0, 0.5), ("boing", 5.0, 0.6), ("thunk", 6.45, 0.6)]),

    # a boss "sad backstory" told by the narrator, ending on the boss's ID badge
    "60-mall-cop-story": lambda o: story(o, [
        Shot(V6.format("boss_mall_cop"), 1.0, 4.0, speed=0.7, z0=1.12, z1=1.0, cy=900, punch=False, hit=2.86),
        Shot(V6.format("boss_mall_cop"), 3.9, 2.1, speed=1.0, z0=1.0, z1=1.2, cx=540, cy=960),
        Shot(V6.format("boss_mall_cop"), 6.0, 2.35, speed=0.85, z0=1.0, z1=1.12, cx=540, cy=900),
    ], [
        (0.05, "narrator", "He guarded the Mega Mall for twenty years."),
        (2.75, "narrator", "Then the Glo got him."),
        (4.25, "narrator", "Beat him, and the Glo lets go."),
        (6.3, "narrator", "Who should we free next?"),
    ], head=[("THE MALL COP'S", 80, S.WHITE), ("SAD BACKSTORY", 80, S.GREEN)], beat=("quiz", 0.2, 4.0),
        sfx=[("reveal", 4.05, 0.4)]),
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
