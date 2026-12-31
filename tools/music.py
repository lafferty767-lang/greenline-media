"""Original background music for GREENLINE shorts: a different catchy track for every video.

Every note here is composed for GREENLINE (original melodies and grooves, nothing copied). The notes are played
with the free GeneralUser GS SoundFont, whose license allows any music use, private or commercial
(github.com/mrbumpy409/GeneralUser-GS, saved at ~/.cache/sf2/GeneralUser-GS.sf2), through tinysoundfont
(pip install tinysoundfont --no-deps). The 808 bass, cowbell, chip sounds, risers and crickets are made in numpy.

    track(style, seconds, drop, seed=0, bpm=None, cut=None, accents=()) -> stereo float32 at sound.SR

The drop (the moment everything comes in) lands exactly on `drop` seconds, on a downbeat, so put it on the
video's big moment. Before it there is a teaser of the same hook, a build, and (for most styles) a half-beat of
silence. cut=(a, b) stops the music from a to b for a comic pause, with crickets. accents=[beat, ...] adds a
cymbal and fill at those beats (beat 0 is the drop, -4 is one bar before).

styles (each picks its key and hook from `seed`, so two videos in the same style still sound different):
  "quiz"    marimba hook and ticking hats, a snare build, then a bright tropical drop (steel drum, offbeat chords)
  "sneaky"  cartoon tiptoe: swung pizzicato bass and a bassoon hook, then the full band with tuba and brass
  "sad"     sad piano, a dark choir and timpani swell, then an epic drop (taiko, horns, racing strings)
  "phonk"   cowbell hook, sliding 808 bass, trap hats, filtered until the drop
  "chip"    8-bit square-wave hook and arpeggios, half-time teaser, then fast chip drums
"""

import os

import numpy as np
import tinysoundfont as tsf
from scipy.signal import butter, fftconvolve, sosfilt

import sound

SR = sound.SR
SF2 = os.path.expanduser("~/.cache/sf2/GeneralUser-GS.sf2")

# General MIDI drum notes
KICK, RIM, SNARE, CLAP, SNARE2, HAT, PEDAL, OPEN, CRASH, RIDE, TAMB, COWBELL = 36, 37, 38, 39, 40, 42, 44, 46, 49, 51, 54, 56
CLAVES, SHAKER, WOOD_HI, WOOD_LO, TOM_LO, TOM_MID, TOM_HI = 75, 70, 76, 77, 45, 47, 50
KIT = dict(standard=0, power=16, electronic=24, tr808=25, dance=26, jazz=32, orchestral=48)
# General MIDI instruments used below
PIANO, CELESTE, MARIMBA, XYLO, PIZZ, HARP, TIMPANI, STRINGS_FAST, STRINGS_SLOW, TREMOLO, CELLO = 0, 8, 12, 13, 45, 46, 47, 48, 49, 44, 42
CHOIR, OOHS, BRASS, HORNS, TRUMPET_MUTED, TUBA, BASSOON, CLARINET = 52, 53, 61, 60, 59, 58, 70, 71
SYNTH_BASS, SQUARE, SAW, POLYSYNTH, STEEL_DRUMS, KALIMBA, TAIKO, FINGER_BASS = 38, 80, 81, 90, 114, 108, 116, 33


# ---------------------------------------------------------------------------------------------------- engine

class Part:
    def __init__(self, preset=0, kit=None, gain=1.0, pan=0.0, pump=0.0, verb=0.0, muffle=None):
        self.preset, self.drums = (KIT[kit], True) if kit else (preset, False)
        self.gain, self.pan, self.pump, self.verb, self.muffle = gain, pan, pump, verb, muffle
        self.notes = []  # (beat, midi note, length in beats, velocity)


class Song:
    """Beat 0 is the drop; earlier beats are negative. sec() turns a beat into a video second."""

    def __init__(self, seconds, drop, bpm, swing=0.0):
        self.T, self.drop, self.bpm, self.swing = seconds, drop, bpm, swing
        self.spb = 60.0 / bpm
        self.parts, self.raw, self.kicks, self.gates = {}, [], [], []
        self.first = int(np.floor(-drop / self.spb)) - 2   # a little before the video starts, so notes ring in
        self.last = int(np.ceil((seconds - drop) / self.spb)) + 1

    def beats(self, a=None, b=None, step=1.0):
        a = self.first if a is None else max(a, self.first)
        b = self.last if b is None else min(b, self.last)
        return np.arange(np.ceil(a / step) * step, b - 1e-9, step)

    def sec(self, beat):
        if self.swing and abs(beat % 1 - 0.5) < 1e-6:
            beat += self.swing
        return self.drop + beat * self.spb

    def part(self, name, *a, **k):
        self.parts[name] = Part(*a, **k)
        return self.parts[name]

    def note(self, name, beat, pitch, length=0.25, vel=100):
        if self.first <= beat <= self.last:
            self.parts[name].notes.append((float(beat), int(pitch), float(length), int(np.clip(vel, 1, 127))))

    def chord(self, name, beat, pitches, length=0.25, vel=90):
        for p in pitches:
            self.note(name, beat, p, length, vel)

    def kick(self, name, beat, vel=118, pitch=KICK):
        """A kick that also drives the sidechain pump on parts with pump > 0."""
        self.note(name, beat, pitch, 0.25, vel)
        self.kicks.append(self.sec(beat))

    def add(self, beat, audio, gain=1.0, gated=True, at=None):
        """A numpy-made stereo sound at a beat (or at a video second with at=)."""
        self.raw.append((self.sec(beat) if at is None else at, audio, gain, gated))

    def gate(self, a, b, fade=0.03):
        self.gates.append((a, b, fade))

    def render(self):
        t0 = self.sec(self.first) - 0.05
        n = int((self.T - t0) * SR) + 1
        t = t0 + np.arange(n) / SR
        mix = np.zeros((n, 2), np.float32)
        loose = np.zeros((n, 2), np.float32)
        for p in self.parts.values():
            if not p.notes:
                continue
            x = _play(p, self, t0, n)
            if p.muffle:
                hz, a, b = p.muffle  # lowpassed until beat a, opening up by beat b
                m = np.clip((t - self.sec(a)) / max(self.sec(b) - self.sec(a), 1e-3), 0, 1)[:, None]
                x = _lowpass(x, hz) * (1 - m) + x * m
            if p.verb:
                x = _reverb(x, p.verb)
            if p.pump:
                x = x * _pump(t, self.kicks, p.pump)[:, None]
            if p.pan:
                ang = (p.pan + 1) * np.pi / 4
                x = x * np.array([np.cos(ang), np.sin(ang)], np.float32) * np.sqrt(2)
            mix += x * p.gain
        for at, audio, gain, gated in self.raw:
            i = int(round((at - t0) * SR))
            if i >= n:
                continue
            a = audio[max(0, -i):]
            i = max(i, 0)
            j = min(n, i + len(a))
            (mix if gated else loose)[i:j] += a[: j - i] * gain
        g = np.ones(n, np.float32)
        for a, b, fade in self.gates:
            g = np.minimum(g, np.clip(np.maximum((a - t) / fade, (t - b) / 0.004), 0, 1))
        out = (mix * g[:, None] + loose)[int(round(-t0 * SR)):][: int(self.T * SR)]
        return _master(out)


def _play(part, song, t0, n):
    syn = tsf.Synth(samplerate=SR)
    sf = syn.sfload(SF2)
    syn.program_select(0, sf, 128 if part.drums else 0, part.preset, part.drums)
    ev = []
    for beat, pitch, length, vel in part.notes:
        a = song.sec(beat)
        b = max(song.sec(beat + length) if not song.swing else a + length * song.spb, a + 0.01)
        ev += [(a, 1, pitch, vel), (b, 0, pitch, 0)]
    ev.sort(key=lambda e: (e[0], e[1]))
    out = np.zeros((n, 2), np.float32)
    pos = 0
    for at, on, pitch, vel in ev:
        i = min(max(int(round((at - t0) * SR)), pos), n)
        if i > pos:
            out[pos:i] = np.frombuffer(syn.generate(i - pos), np.float32).reshape(-1, 2)
            pos = i
        if on:
            syn.noteon(0, pitch, vel)
        else:
            syn.noteoff(0, pitch)
    if pos < n:
        out[pos:] = np.frombuffer(syn.generate(n - pos), np.float32).reshape(-1, 2)
    return out


def _lowpass(x, hz, order=2):
    return sosfilt(butter(order, hz, "low", fs=SR, output="sos"), x, axis=0).astype(np.float32)


def _highpass(x, hz, order=2):
    return sosfilt(butter(order, hz, "high", fs=SR, output="sos"), x, axis=0).astype(np.float32)


_IR = {}


def _reverb(x, amount, decay=0.22):
    if decay not in _IR:
        r = np.random.default_rng(11)
        k = int(decay * 6 * SR)
        tt = np.arange(k) / SR
        ir = r.standard_normal((k, 2)) * np.exp(-tt / decay)[:, None] * np.minimum(1, tt / 0.012)[:, None]
        ir = _lowpass(ir, 4500)
        _IR[decay] = ir / np.sqrt((ir ** 2).sum(0))
    ir = _IR[decay]
    wet = np.stack([fftconvolve(x[:, c], ir[:, c])[: len(x)] for c in range(2)], 1)
    return (x + amount * wet).astype(np.float32)


def _pump(t, kicks, depth, tau=0.12):
    g = np.ones(len(t), np.float32)
    for k in kicks:
        i, j = np.searchsorted(t, [k, k + 0.6])
        if j > i:
            g[i:j] = np.minimum(g[i:j], 1 - depth * np.exp(-(t[i:j] - k) / tau))
    return g


def _master(x):
    """Same loudness for every style: the loudest second sits at -14 dBFS RMS, then a soft limiter."""
    w = SR // 2
    c = np.concatenate([[0.0], np.cumsum((x.astype(np.float64) ** 2).mean(1))])
    peak_rms = np.sqrt(max(((c[w:] - c[:-w]) / w).max(), 0)) if len(x) > w else 0
    if peak_rms > 1e-6:
        x = x * (10 ** (-14 / 20) / peak_rms)
    return (np.tanh(x * 1.1) / 1.1).astype(np.float32)


def stereo(x, width=0.0):
    x = x.astype(np.float32)
    if not width:
        return np.stack([x, x], 1)
    d = int(width * SR)
    return np.stack([x, np.concatenate([np.zeros(d, np.float32), x[:-d]])], 1)


# ---------------------------------------------------------------------------------------------------- numpy sounds

def bass808(f, seconds, glide_from=None, glide=0.07):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    fr = np.full(n, f, float)
    if glide_from:
        fr = f + (glide_from - f) * np.exp(-t / glide)
    fr = fr * (1 + 0.9 * np.exp(-t / 0.012))  # knock at the start
    x = np.sin(2 * np.pi * np.cumsum(fr) / SR) * np.exp(-t / max(seconds * 0.9, 0.2))
    x = np.tanh(2.6 * x) * 0.8  # drive adds harmonics, so phone speakers can hear the bass
    x[-int(0.02 * SR):] *= np.linspace(1, 0, int(0.02 * SR))
    return stereo(x)


def cowbell(f, seconds=0.24):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = sound.pulse(f, n, 0.5, 20) + 0.8 * sound.pulse(f * 1.4815, n, 0.5, 14)
    x = sosfilt(butter(2, [f * 0.9, f * 5], "band", fs=SR, output="sos"), x)
    x = x * (0.75 * np.exp(-t / 0.035) + 0.25 * np.exp(-t / 0.16))
    return stereo(x * 0.55, 0.006)


def chip(f, seconds, duty=0.25, decay=0.18):
    n = int(seconds * SR)
    x = sound.pulse(f, n, duty, 30) * sound.env(n, attack=0.003, decay=decay, sustain=0.35, release=0.02)
    return stereo(x * 0.35)


def noise_hit(seconds=0.12, hp=2000, decay=0.05, seed=0):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = _highpass(np.random.default_rng(seed).standard_normal(n).astype(np.float32), hp) * np.exp(-t / decay)
    return stereo(x * 0.4)


def riser(seconds):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    u = t / seconds
    noise = _highpass(np.random.default_rng(5).standard_normal(n).astype(np.float32), 1500)
    f = 220 * 2 ** (3 * u)
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR)
    x = (0.5 * noise * u ** 2.2 + 0.25 * tone * u ** 1.5)
    return stereo(x * 0.5, 0.01)


def crickets(seconds):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = np.zeros(n)
    for c0 in np.arange(0.05, seconds - 0.1, 0.42):
        for k in range(3):
            a = c0 + k * 0.032
            m = (t >= a) & (t < a + 0.02)
            x[m] += np.sin(2 * np.pi * 4300 * (t[m] - a)) * np.sin(np.pi * (t[m] - a) / 0.02)
    return stereo(x * 0.12, 0.004)


# ---------------------------------------------------------------------------------------------------- helpers

def triad(root, minor=False, inv=0):
    p = [root, root + (3 if minor else 4), root + 7]
    for _ in range(inv):
        p = p[1:] + [p[0] + 12]
    return p


def hz(m):
    return sound.hz(m)


def build(s, name, a=-4, b=-0.5, pitch=SNARE, peak=118):
    """Snare build-up from beat a to b: 8ths, then 16ths, then 32nds, getting louder."""
    span = b - a
    beat = a
    while beat < b - 1e-6:
        u = (beat - a) / span
        s.note(name, beat, pitch, 0.1, 45 + (peak - 45) * u)
        beat += 0.5 if u < 0.5 else 0.25 if u < 0.75 else 0.125


def drop_gap(s, beats=0.5):
    s.gate(s.sec(-beats), s.sec(0) - 0.002, fade=0.02)


# ---------------------------------------------------------------------------------------------------- styles

# major key, vi IV I V; hooks are (16th step, semitones above the tonic, 16ths long) per bar
QUIZ_PROG = [(9, True), (5, False), (0, False), (7, False)]
QUIZ_HOOKS = [
    [[(0, 4, 2), (3, 4, 2), (6, 7, 3), (10, 4, 2), (12, 2, 3)],
     [(0, 0, 2), (3, 0, 2), (6, 2, 3), (10, 0, 2), (12, -3, 3)],
     [(0, 4, 2), (3, 4, 2), (6, 7, 3), (10, 4, 2), (12, 7, 3)],
     [(0, 2, 2), (3, 2, 2), (6, -1, 3), (10, 2, 2), (12, 7, 4)]],
    [[(0, 12, 2), (2, 11, 2), (4, 9, 3), (7, 7, 3), (10, 9, 2), (12, 4, 4)],
     [(0, 5, 2), (2, 4, 2), (4, 0, 3), (7, 2, 3), (10, 4, 2), (12, 0, 4)],
     [(0, 7, 2), (2, 4, 2), (4, 7, 3), (7, 9, 3), (10, 7, 2), (12, 4, 4)],
     [(0, 2, 2), (2, 4, 2), (4, 7, 3), (7, 11, 3), (10, 14, 6)]],
    [[(0, 4, 2), (2, 4, 2), (4, 4, 2), (6, 2, 2), (8, 0, 3), (11, 2, 3), (14, 4, 2)],
     [(0, 0, 2), (2, 0, 2), (4, 0, 2), (6, -1, 2), (8, -3, 3), (11, -1, 3), (14, 0, 2)],
     [(0, 4, 2), (2, 4, 2), (4, 4, 2), (6, 7, 2), (8, 9, 3), (11, 7, 3), (14, 4, 2)],
     [(0, 2, 2), (3, 2, 3), (6, 4, 2), (8, 2, 2), (10, -1, 2), (12, -5, 4)]],
]


def quiz(T, drop, seed=0, bpm=120, accents=()):
    key = [0, 2, 5, 7, 9, 10, 3][seed % 7]
    key -= 12 if key > 5 else 0
    hook = QUIZ_HOOKS[(seed // 7 + seed) % 3]
    s = Song(T, drop, bpm)
    s.part("drums", kit="tr808", gain=0.9)
    s.part("tick", kit="standard", gain=1.0, pan=0.3)
    s.part("bass", SYNTH_BASS, gain=0.9, pump=0.5)
    s.part("marimba", MARIMBA, gain=3.0, verb=0.25, pan=-0.15)
    s.part("sparkle", CELESTE, gain=1.0, verb=0.35, pan=0.25)
    s.part("lead", STEEL_DRUMS, gain=2.0, verb=0.2)
    s.part("lead2", SQUARE, gain=0.5, verb=0.2, pan=0.2)
    s.part("chords", POLYSYNTH, gain=0.7, pump=0.55, verb=0.25)
    for bar in range(s.first // 4 - 1, s.last // 4 + 1):
        b0 = bar * 4
        root, minor = QUIZ_PROG[bar % 4]
        tonic = 60 + key
        before = b0 < 0
        for step, deg, ln in hook[bar % 4]:
            beat = b0 + step / 4
            if before:
                s.note("marimba", beat, tonic + 12 + deg, ln / 4, 100)
                s.note("sparkle", beat, tonic + 24 + deg, ln / 4, 60)
            else:
                s.note("lead", beat, tonic + 12 + deg, ln / 4, 112)
                s.note("lead2", beat, tonic + 12 + deg, ln / 4, 80)
                s.note("marimba", beat, tonic + 12 + deg, ln / 4, 45)
        bass_root = 36 + key + root - (12 if root + key > 9 else 0)
        for k in range(8):
            beat = b0 + k / 2
            if before:
                if k % 2 == 0 and b0 < -4:
                    s.note("bass", beat, bass_root, 0.3, 85)
            else:
                s.note("bass", beat, bass_root + (12 if k % 2 else 0), 0.4, 105)
                if k % 2:
                    s.chord("chords", beat, triad(tonic + root - (12 if root > 6 else 0), minor, 1), 0.3, 95)
        for k in range(16):
            beat = b0 + k / 4
            if before:
                if b0 < -4:
                    s.note("tick", beat, HAT if k % 2 else RIM, 0.1, 70 if k % 4 == 0 else 45)
                    if k == 0:
                        s.note("drums", beat, KICK, 0.2, 90)
            else:
                if k % 4 == 0:
                    s.kick("drums", beat, 120)
                if k in (4, 12):
                    s.note("drums", beat, CLAP, 0.2, 115)
                if k % 4 == 2:
                    s.note("drums", beat, OPEN, 0.2, 80)
                elif k % 2:
                    s.note("drums", beat, HAT, 0.1, 55)
    build(s, "drums", -4, -0.5, SNARE)
    s.add(-4, riser(4 * s.spb - 0.5 * s.spb), 0.6)
    s.note("drums", 0, CRASH, 1, 120)
    s.note("drums", 8, CRASH, 1, 100)
    drop_gap(s)
    for a in accents:
        s.note("drums", a, CRASH, 1, 110)
    return s


# minor key cartoon tiptoe; hooks are (beat, semitones above the tonic, beats long) over 2 bars
SNEAKY_HOOKS = [
    [(0, 0, .3), (1, 3, .3), (1.5, 5, .3), (2, 6, .3), (2.5, 7, .6), (3.5, 10, .3),
     (4, 7, .3), (4.5, 6, .3), (5, 5, .3), (5.5, 3, .3), (6, 0, .6), (7, -2, .3), (7.5, -1, .3)],
    [(0, 7, .3), (0.5, 8, .3), (1, 7, .3), (1.5, 6, .3), (2, 7, .5), (3, 0, .5),
     (4, 3, .3), (4.5, 5, .3), (5, 6, .3), (5.5, 7, .3), (6, 10, .5), (7, 7, .5)],
    [(0, 0, .25), (0.5, 0, .25), (1, 3, .25), (1.5, 0, .25), (2, 7, .5), (3, 6, .25), (3.5, 5, .25),
     (4, 3, .25), (4.5, 3, .25), (5, 5, .25), (5.5, 3, .25), (6, 0, .5), (6.5, -2, .25), (7, 0, .5)],
]
SNEAKY_BASS = [0, -5, 0, -5, 0, -5, -2, -1]


def sneaky(T, drop, seed=0, bpm=110, accents=()):
    key = [57, 55, 50, 52, 53][seed % 5]  # A, G, D, E, F minor
    key -= 12 if key > 54 else 0
    hook = SNEAKY_HOOKS[(seed // 5 + seed) % 3]
    s = Song(T, drop, bpm, swing=0.08)
    s.part("drums", kit="standard", gain=0.8)
    s.part("snaps", kit="standard", gain=0.9, verb=0.25)
    s.part("bass", PIZZ, gain=0.9, verb=0.15)
    s.part("tuba", TUBA, gain=0.8)
    s.part("bassoon", BASSOON, gain=1.8, verb=0.2, pan=-0.1)
    s.part("clarinet", CLARINET, gain=1.1, verb=0.25, pan=0.2)
    s.part("brass", BRASS, gain=0.9, verb=0.3)
    s.part("xylo", XYLO, gain=0.7, verb=0.25, pan=0.3)
    first_accent = min(accents) if accents else 0
    for two in range(s.first // 8 - 1, s.last // 8 + 1):
        b0 = two * 8
        for beat_in, deg, ln in hook:
            beat = b0 + beat_in
            s.note("bassoon", beat, key + 12 + deg, ln, 105)
            if beat >= first_accent:
                s.note("xylo", beat, key + 36 + deg, ln, 90)
            if beat >= 0:
                s.note("clarinet", beat, key + 24 + deg, ln, 95)
        for k, deg in enumerate(SNEAKY_BASS):
            beat = b0 + k
            s.note("bass", beat, key + deg, 0.3, 110)
            if beat >= 0:
                s.note("tuba", beat, key - 12 + deg, 0.35, 100)
        for k in range(8):
            beat = b0 + k
            if k % 2:
                s.note("snaps", beat, CLAVES, 0.1, 90 if beat < 0 else 60)
            if beat >= first_accent:
                if k % 2 == 0:
                    s.kick("drums", beat, 105 if beat >= 0 else 80)
                else:
                    s.note("drums", beat, SNARE, 0.1, 100 if beat >= 0 else 70)
                s.note("drums", beat + 0.5, HAT, 0.1, 60)
                if beat >= 0:
                    s.note("drums", beat, HAT, 0.1, 75)
                    s.note("drums", beat + 0.5, TAMB, 0.1, 60)
    s.chord("brass", 0, triad(key + 24, True), 0.4, 115)
    s.chord("brass", 3.5, triad(key + 24 + 3, False), 0.3, 105)
    s.chord("brass", 4, triad(key + 24, True), 0.4, 110)
    s.note("drums", 0, CRASH, 1, 115)
    for a in accents:
        s.note("drums", a, CRASH, 1, 105)
        s.note("drums", a - 0.5, TOM_HI, 0.2, 100)
        s.note("drums", a - 0.25, TOM_MID, 0.2, 100)
    drop_gap(s, 0.25)
    return s


def sad(T, drop, seed=0, bpm=105, accents=(-2,)):
    key = [57, 52, 55, 50][seed % 4]  # A, E, G, D minor
    key -= 12 if key > 54 else 0
    dark = min(accents) if accents else -2
    s = Song(T, drop, bpm)
    s.part("piano", PIANO, gain=1.4, verb=0.45)
    s.part("pad", STRINGS_SLOW, gain=0.45, verb=0.4)
    s.part("timp", TIMPANI, gain=1.0, verb=0.3)
    s.part("choir", CHOIR, gain=0.7, verb=0.45)
    s.part("trem", TREMOLO, gain=0.6, verb=0.3)
    s.part("taiko", TAIKO, gain=0.6, verb=0.25)
    s.part("drums", kit="orchestral", gain=0.8, verb=0.25)
    s.part("strings", STRINGS_FAST, gain=1.2, verb=0.25)
    s.part("cello", CELLO, gain=0.8, verb=0.2)
    s.part("brass", BRASS, gain=0.75, verb=0.35)
    s.part("horns", HORNS, gain=2.2, verb=0.35)
    # sad part: i - VI, broken chords and a short sighing tune
    lh = [0, 7, 12, 15, 19, 15, 12, 7]
    for beat in s.beats(None, dark, 0.5):
        bar_root = 0 if (beat // 4) % 2 == 0 else -4
        s.note("piano", beat, key + 12 + bar_root + lh[int(beat * 2) % 8], 0.6, 70)
    for beat in s.beats(None, dark, 2):
        bar_root = 0 if (beat // 4) % 2 == 0 else -4
        s.chord("pad", beat, [key + 24 + bar_root, key + 24 + bar_root + (3 if bar_root == 0 else 4), key + 31 + bar_root], 2, 55)
    tune = [(0, 7, 1), (1, 3, .5), (1.5, 5, .5), (2, 7, 1), (3, 8, 1), (4, 7, .5), (4.5, 3, .5)]
    for beat, deg, ln in tune:
        s.note("piano", dark - 5 + beat, key + 36 + deg, ln, 92)
    # dark turn: timpani roll, choir and tremolo strings swell into the drop
    for k, beat in enumerate(s.beats(dark, 0, 0.125)):
        s.note("timp", beat, key - 12 + 12, 0.1, 50 + 70 * (beat - dark) / -dark)
    s.chord("choir", dark, [key + 12, key + 13, key + 19], -dark, 80)
    s.chord("trem", dark, [key, key + 12, key + 13], -dark, 92)
    s.add(dark, riser(-dark * s.spb), 0.5)
    # epic part: i - VI - VII - i
    prog = [(0, True), (-4, False), (-2, False), (0, True)]
    for beat in s.beats(0, None, 2):
        root, minor = prog[int(beat // 2) % 4]
        s.chord("choir", beat, triad(key + 12 + root, minor), 2, 95)
        s.chord("brass", beat, triad(key + 12 + root, minor, 1), 0.6, 112)
        for k in range(8):
            s.note("strings", beat + k / 4, key + 12 + root + [0, 0, 7, 0, 12, 0, 7, 0][k], 0.2, 100)
            if k % 2 == 0:
                s.note("cello", beat + k / 4, key - 12 + root + (12 if k == 4 else 0), 0.4, 110)
    for beat in s.beats(0, None, 4):
        for d, v in [(0, 125), (0.75, 100), (1.5, 110), (2, 120), (3, 115), (3.5, 105), (3.75, 110)]:
            s.note("taiko", beat + d, 45, 0.3, v)
        s.note("timp", beat, key, 0.5, 120)
        s.note("drums", beat + 3, 38, 0.1, 90)
        s.note("drums", beat + 3.5, 38, 0.1, 100)
    s.note("drums", 0, CRASH, 2, 125)
    melody = [(0, 7, 1), (1, 12, .75), (1.75, 10, .25), (2, 8, 1.5), (3.5, 7, .5), (4, 5, 1), (5, 10, .5), (5.5, 14, .5), (6, 12, 2)]
    for beat, deg, ln in melody:
        s.note("horns", beat, key + 12 + deg, ln, 118)
    return s


PHONK_RIFFS = [
    [0, None, 0, 12, None, 0, 10, None, 0, 7, None, 0, 8, None, 7, None,
     0, None, 0, 12, None, 0, 10, None, 0, 15, None, 12, 10, None, 7, None],
    [12, None, 10, 12, None, 7, None, 8, 7, None, 3, None, 5, None, 7, None,
     12, None, 10, 12, None, 15, None, 14, 12, None, 10, None, 7, None, 10, None],
]


def phonk(T, drop, seed=0, bpm=135, accents=()):
    key = [53, 50, 52, 55][seed % 4]  # F, D, E, G minor
    riff = PHONK_RIFFS[(seed // 4 + seed) % 2]
    s = Song(T, drop, bpm)
    s.part("drums", kit="tr808", gain=1.0)
    s.part("pad", 89, gain=0.35, verb=0.5, pump=0.4)
    roots = [0, 0, -4, -2]
    hits = [0, 7, 10]
    prev = None
    for bar in range(s.first // 4 - 1, s.last // 4 + 1):
        b0 = bar * 4
        before = b0 < 0
        root = roots[bar % 4]
        for k in range(16):
            deg = riff[(bar % 2) * 16 + k]
            if deg is not None:
                s.add(b0 + k / 4, _verbed(cowbell(hz(key + 12 + deg))), 0.8 if before else 0.9)
            beat = b0 + k / 4
            if before:
                if k % 2 == 0 and b0 >= -8:
                    s.note("drums", beat, HAT, 0.1, 60)
                continue
            if k in hits:
                s.kick("drums", beat, 120)
                f = hz(key - 12 + root)
                nxt = ([h for h in hits if h > k] + [16])[0]
                s.add(beat, bass808(f, (nxt - k) / 4 * s.spb, prev), 0.75)
                prev = f
            if k in (4, 12):
                s.note("drums", beat, CLAP, 0.2, 120)
                s.note("drums", beat, SNARE, 0.2, 90)
            hat_vel = 70 if k % 2 == 0 else 50
            s.note("drums", beat, HAT, 0.1, hat_vel)
            if k == 15 and bar % 2:
                for r in range(3):
                    s.note("drums", beat + r / 12, HAT, 0.05, 65)
        if not before:
            s.chord("pad", b0, triad(key + 12 + root, root == 0), 4, 70)
    s.note("drums", 0, CRASH, 1, 120)
    build(s, "drums", -4, -0.5, CLAP, 110)
    s.add(-4, riser(3.5 * s.spb), 0.5)
    drop_gap(s)
    return s


def _verbed(x):
    return _reverb(x, 0.35, 0.18)


CHIP_HOOKS = [
    [[(0, 12, 2), (2, 16, 2), (4, 19, 2), (6, 24, 2), (8, 23, 1), (9, 24, 1), (10, 19, 2), (12, 16, 2), (14, 19, 2)],
     [(0, 14, 2), (2, 19, 2), (4, 23, 2), (6, 26, 2), (8, 24, 1), (9, 23, 1), (10, 19, 2), (12, 14, 2), (14, 11, 2)],
     [(0, 12, 2), (2, 16, 2), (4, 21, 2), (6, 24, 2), (8, 23, 1), (9, 21, 1), (10, 16, 2), (12, 21, 2), (14, 24, 2)],
     [(0, 17, 2), (2, 21, 2), (4, 24, 2), (6, 29, 2), (8, 28, 1), (9, 26, 1), (10, 24, 3), (13, 21, 1), (14, 19, 2)]],
    [[(0, 16, 3), (3, 16, 3), (6, 19, 2), (8, 21, 2), (10, 19, 2), (12, 16, 2), (14, 12, 2)],
     [(0, 14, 3), (3, 14, 3), (6, 19, 2), (8, 23, 2), (10, 21, 2), (12, 19, 2), (14, 14, 2)],
     [(0, 12, 3), (3, 12, 3), (6, 16, 2), (8, 21, 2), (10, 19, 2), (12, 16, 2), (14, 12, 2)],
     [(0, 17, 3), (3, 17, 3), (6, 21, 2), (8, 24, 4), (12, 23, 2), (14, 19, 2)]],
]
CHIP_PROG = [(0, False), (7, False), (9, True), (5, False)]


def chip_style(T, drop, seed=0, bpm=150, accents=()):
    key = [60, 62, 65, 67, 57][seed % 5]
    key -= 12 if key > 62 else 0
    hook = CHIP_HOOKS[(seed // 5 + seed) % 2]
    s = Song(T, drop, bpm)
    for bar in range(s.first // 4 - 1, s.last // 4 + 1):
        b0 = bar * 4
        before = b0 < 0
        root, minor = CHIP_PROG[bar % 4]
        for st, deg, ln in hook[bar % 4]:
            beat = b0 + st / 4
            s.add(beat, chip(hz(key + deg), ln * s.spb / 4 * 0.9, 0.25), 0.8 if before else 1.0)
        tones = triad(key + root, minor)
        for k in range(16):
            beat = b0 + k / 4
            if not before or b0 >= -4:
                s.add(beat, chip(hz(tones[k % 3] + 12), s.spb / 4 * 0.8, 0.125, 0.05), 0.35)
            if k % 2 == 0:
                s.add(beat, chip(hz(key - 12 + root + (12 if k % 4 else 0)), s.spb / 2 * 0.8, 0.5, 0.1), 0.55 if not before else 0.35)
            if before:
                continue
            if k % 4 == 0:
                s.add(beat, stereo(sound.kick()[: int(0.2 * SR)] * 0.5), 1.0)
                s.kicks.append(s.sec(beat))
            if k in (4, 12):
                s.add(beat, noise_hit(0.15, 1500, 0.06, k), 1.1)
            if k % 2:
                s.add(beat, noise_hit(0.04, 7000, 0.012, k), 0.6)
    for b in np.arange(-4, -0.5, 0.25):
        s.add(b, noise_hit(0.08, 1800, 0.04, int(b * 8) % 7), 0.3 + 0.9 * (b + 4) / 3.5)
    drop_gap(s)
    return s


EPIANO = 4


def crackle(seconds, seed=0):
    """Quiet vinyl hiss with little pops, for the lo-fi bed."""
    r = np.random.default_rng(seed)
    n = int(seconds * SR)
    x = _lowpass(r.standard_normal((n, 1)).astype(np.float32) * 0.02, 3000)
    pops = np.zeros((n, 1), np.float32)
    for i in r.integers(0, n, int(seconds * 6)):
        k = min(n - i, 60)
        pops[i:i + k, 0] += r.uniform(0.05, 0.2) * np.exp(-np.arange(k) / 8) * r.choice([-1, 1])
    return np.repeat(x + pops, 2, axis=1)


def lofi(T, drop, seed=0, bpm=80, accents=()):
    """Mellow lo-fi beat like the Roblox story videos use: muffled Rhodes 7th chords (ii-V-I-vi), soft swung
    boom-bap drums, round bass and vinyl crackle. No build or drop: it just plays under the narration."""
    key = [60, 62, 57, 65][seed % 4]
    key -= 12 if key > 61 else 0
    s = Song(T, drop, bpm, swing=0.07)
    far = 1e6  # muffle until a beat that never comes = always muffled
    s.part("keys", EPIANO, gain=1.3, verb=0.35, muffle=(2400, far, far + 1))
    s.part("top", KALIMBA, gain=0.5, verb=0.45, muffle=(3500, far, far + 1))
    s.part("bass", FINGER_BASS, gain=1.0, muffle=(900, far, far + 1))
    s.part("drums", kit="standard", gain=0.85, muffle=(5000, far, far + 1))
    prog = [(2, [0, 3, 7, 10]), (7, [0, 4, 7, 10]), (0, [0, 4, 7, 11]), (9, [0, 3, 7, 10])]
    tune = [[(1.5, 2), (3, 1)], [(0.5, 3), (2.5, 2)], [(1, 1), (2, 2), (3.5, 3)], [(1.5, 0)]]
    for bar in range(s.first // 4 - 1, s.last // 4 + 1):
        b0 = bar * 4
        root, shape = prog[bar % 4]
        r = key + root
        notes = [r + x for x in shape]
        while min(notes) < 52:
            notes = [x + 12 for x in notes]
        while min(notes) > 60:
            notes = [x - 12 for x in notes]
        s.chord("keys", b0, notes, 2.4, 64)
        s.chord("keys", b0 + 2.5, notes, 1.3, 50)
        for beat, i in tune[bar % 4]:
            s.note("top", b0 + beat, sorted(notes)[i] + 12, 0.5, 52)
        low = r - 24
        while low < 36:
            low += 12
        s.note("bass", b0, low, 1.4, 92)
        s.note("bass", b0 + 2.5, low + (7 if bar % 2 else 0), 1.0, 80)
        for beat, v in ((0, 92), (1.75, 60), (2.5, 85)):
            s.note("drums", b0 + beat, KICK, 0.25, v)
        for beat in (1, 3):
            s.note("drums", b0 + beat, SNARE, 0.25, 62)
        for k in range(8):
            s.note("drums", b0 + k / 2, HAT, 0.1, 42 if k % 2 == 0 else 28)
    s.add(0, crackle(T + 1, seed), 1.0, gated=False, at=0)
    return s


STYLES = dict(quiz=quiz, sneaky=sneaky, sad=sad, phonk=phonk, chip=chip_style, lofi=lofi)


def track(style, seconds, drop, seed=0, bpm=None, cut=None, accents=(), mute=None):
    """mute=(a, b): silence the music from a to b (no crickets), e.g. a hard stop before the drop."""
    kw = dict(seed=seed, accents=tuple(accents))
    if bpm:
        kw["bpm"] = bpm
    s = STYLES[style](seconds, drop, **kw)
    if mute:
        s.gate(*mute, fade=0.03)
    if cut:
        a, b = cut
        s.gate(a, b, fade=0.04)
        s.add(0, crickets(b - a), 1.0, gated=False, at=a)
    return s.render()


def bpm_between(a, b, beats, near=110):
    """The tempo that puts video seconds a and b exactly `beats` apart (doubled or halved to stay near `near`)."""
    bpm = 60 * beats / (b - a)
    while bpm < near / 1.4:
        bpm *= 2
    while bpm > near * 1.4:
        bpm /= 2
    return bpm


if __name__ == "__main__":
    import sys
    out = sys.argv[1] if len(sys.argv) > 1 else "music-previews"
    os.makedirs(out, exist_ok=True)
    for i, name in enumerate(STYLES):
        x = track(name, 12.0, 6.0, seed=i)
        sound.write_wav(os.path.join(out, f"{name}.wav"), x)
        print("wrote", name)
