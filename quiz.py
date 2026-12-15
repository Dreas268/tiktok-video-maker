"""
Quiz video mode: "Only real fans get 5/5" multiple-choice quizzes.

job = {
  "type": "quiz",
  "topic": "GTA VI",
  "hook_text": "ONLY REAL GTA 6 FANS GET 5/5",
  "intro_voice": "Only real GTA 6 fans get all five. Keep score!",
  "narrator": "male",
  "questions": [
     {"q": "...", "options": ["..","..","..",".."], "answer": 1, "fact": "..."}
  ],
  "outro_text": "COMMENT YOUR SCORE",
  "outro_voice": "How many did you get? Comment your score!"
}
"""
import math
import os
import subprocess
import wave

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import render as R

W, H, FPS = R.W, R.H, R.FPS
SR = 24000
LETTERS = "ABCD"
COUNTDOWN = 4            # seconds viewers get to answer
OPT_X, OPT_W, OPT_H = 70, 830, 138   # keep clear of TikTok's right-side buttons
OPT_Y = [800, 968, 1136, 1304]

THEMES = {   # background colour pairs (top, bottom) in BGR
    "neon": [(120, 40, 200), (90, 30, 25)],
    "ocean": [(160, 90, 20), (40, 20, 10)],
    "fire": [(30, 60, 200), (20, 10, 40)],
    "forest": [(60, 140, 40), (20, 35, 10)],
}


def font(size):
    return ImageFont.truetype(R.FONT_FILE, size)


# ---------------------------------------------------------------- audio
def speak(text, narrator, path):
    """Voice one line, return mono float32 samples at 24 kHz."""
    R.make_voice(text, narrator, path)
    raw = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", path, "-f", "s16le", "-ac", "1",
                          "-ar", str(SR), "-"], capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    # trim silence at both ends so the pacing stays tight
    idx = np.where(np.abs(a) > 0.01)[0]
    if len(idx):
        a = a[max(0, idx[0] - 600): idx[-1] + 2400]
    return a


def tone(freqs, dur, vol=0.25, decay=8.0):
    t = np.arange(int(SR * dur)) / SR
    s = sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs)
    return (s * np.exp(-decay * t) * vol).astype(np.float32)


TICK = tone([1500], 0.05, 0.18, 60)
TOCK = tone([1100], 0.05, 0.15, 60)
DING = np.concatenate([tone([880, 1320], 0.12, 0.25, 10), tone([1175, 1760], 0.5, 0.25, 5)])
WHOOSH_T = np.arange(int(SR * 0.25)) / SR
WHOOSH = (np.random.default_rng(1).standard_normal(len(WHOOSH_T)) *
          np.sin(np.pi * WHOOSH_T / 0.25) * 0.05).astype(np.float32)


def mix(track, clip, t):
    i = int(t * SR)
    end = min(len(track), i + len(clip))
    if end > i:
        track[i:end] += clip[:end - i]


# ---------------------------------------------------------------- drawing layers (RGBA, cropped)
def text_layer(lines, size, fill, stroke=0, stroke_fill=(0, 0, 0, 255), spacing=8, align="center"):
    f = font(size)
    widths = [f.getlength(l) for l in lines]
    asc, desc = f.getmetrics()
    lh = asc + desc
    w = int(max(widths) + 2 * stroke + 4)
    h = int(lh * len(lines) + spacing * (len(lines) - 1) + 2 * stroke + 4)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, l in enumerate(lines):
        x = (w - widths[i]) / 2 if align == "center" else stroke
        d.text((x, stroke + i * (lh + spacing)), l, font=f, fill=fill,
               stroke_width=stroke, stroke_fill=stroke_fill)
    return img


def wrap_fit(text, max_w, sizes, max_lines):
    for s in sizes:
        lines = R.wrap(text, s, max_w)
        if len(lines) <= max_lines:
            return lines, s
    return R.wrap(text, sizes[-1], max_w)[:max_lines], sizes[-1]


def box(w, h, fill, radius=34, outline=None, width=0):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(img).rounded_rectangle([0, 0, w - 1, h - 1], radius, fill=fill,
                                          outline=outline, width=width)
    return img


def paste_center(base, layer, cx, cy):
    base.alpha_composite(layer, (int(cx - layer.width / 2), int(cy - layer.height / 2)))


def option_layer(letter, text, state):
    """state: normal | correct | wrong"""
    colors = {"normal": (255, 255, 255, 235), "correct": (40, 190, 80, 255), "wrong": (255, 255, 255, 110)}
    txtc = {"normal": (20, 20, 30, 255), "correct": (255, 255, 255, 255), "wrong": (40, 40, 50, 200)}
    img = box(OPT_W, OPT_H, colors[state], radius=36)
    d = ImageDraw.Draw(img)
    circ = (255, 205, 0, 255) if state != "correct" else (255, 255, 255, 255)
    d.ellipse([22, 24, 22 + 90, 24 + 90], fill=circ)
    lf = font(60)
    d.text((22 + 45 - lf.getlength(letter) / 2, 24 + 6), letter, font=lf, fill=(20, 20, 30, 255))
    lines, size = wrap_fit(text.upper(), OPT_W - 170, [62, 54, 46, 40], 2)
    t = text_layer(lines, size, txtc[state], spacing=2, align="left")
    img.alpha_composite(t, (135, int((OPT_H - t.height) / 2)))
    if state == "correct":
        ck = text_layer(["✓"], 70, (255, 255, 255, 255)) if False else None  # Anton has no check mark
    return img


def to_bgra(img):
    a = np.array(img)              # RGBA
    return cv2.cvtColor(a, cv2.COLOR_RGBA2BGRA)


def blend(frame, layer, x, y, opacity=1.0):
    """Alpha-blend a BGRA layer onto a BGR frame at (x, y), clipped to the frame."""
    h, w = layer.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    sub = layer[y0 - y:y1 - y, x0 - x:x1 - x]
    a = sub[:, :, 3:4].astype(np.float32) * (opacity / 255.0)
    roi = frame[y0:y1, x0:x1].astype(np.float32)
    frame[y0:y1, x0:x1] = (roi * (1 - a) + sub[:, :, :3].astype(np.float32) * a).astype(np.uint8)


# ---------------------------------------------------------------- background
def make_background(theme):
    top, bot = [np.array(c, np.float32) for c in THEMES.get(theme, THEMES["neon"])]
    BH, BW = int(H * 1.3), int(W * 1.3)
    g = np.linspace(0, 1, BH, dtype=np.float32)[:, None, None]
    img = (top * (1 - g) + bot * g) * np.ones((BH, BW, 3), np.float32)
    small = np.zeros((BH // 4, BW // 4, 3), np.uint8)
    rng = np.random.default_rng(7)
    for _ in range(18):
        c = tuple(int(v) for v in rng.integers(80, 255, 3))
        cv2.circle(small, (int(rng.integers(0, BW // 4)), int(rng.integers(0, BH // 4))),
                   int(rng.integers(8, 40)), c, -1, cv2.LINE_AA)
    small = cv2.GaussianBlur(small, (0, 0), 10)
    img = cv2.add(img.astype(np.uint8), cv2.resize(small, (BW, BH)) // 3)
    return img


def bg_frame(bg, t):
    BH, BW = bg.shape[:2]
    dx = (BW - W) / 2 + math.sin(t * 0.35) * (BW - W) / 2.2
    dy = (BH - H) / 2 + math.cos(t * 0.27) * (BH - H) / 2.2
    M = np.array([[1, 0, -dx], [0, 1, -dy]], np.float32)
    return cv2.warpAffine(bg, M, (W, H), flags=cv2.INTER_LINEAR)


# ---------------------------------------------------------------- build
def render_quiz(job, out_path):
    os.makedirs(R.WORK, exist_ok=True)
    narrator = "male" if str(job.get("narrator", "male")).lower().startswith("m") else "female"
    qs = job["questions"]
    n = len(qs)
    topic = job.get("topic", "Quiz").upper()
    hook = job.get("hook_text") or f"ONLY REAL FANS GET {n}/{n}"

    # ---- voice lines
    def say(text, name):
        return speak(text, narrator, os.path.join(R.WORK, name + ".wav"))

    intro = say(job.get("intro_voice") or f"Only real fans get all {n}. Keep score!", "intro")
    q_audio, a_audio = [], []
    for i, q in enumerate(qs):
        q_audio.append(say(f"Question {i + 1}. {q['q']}", f"q{i}"))
        ans = q["options"][q["answer"]]
        line = f"It's {LETTERS[q['answer']]}. {ans}." + (" " + q["fact"] if q.get("fact") else "")
        a_audio.append(say(line, f"a{i}"))
    outro = say(job.get("outro_voice") or "How many did you get? Comment your score!", "outro")

    # ---- timeline
    events = []   # (kind, index, start, end)
    t = 0.0
    intro_end = max(1.6, len(intro) / SR)
    events.append(("intro", -1, 0.0, intro_end))
    t = intro_end
    audio_marks = [(intro, 0.0)]
    sfx = []
    for i in range(n):
        q0 = t
        audio_marks.append((q_audio[i], q0 + 0.25))
        sfx.append((WHOOSH, q0))
        cd0 = q0 + 0.25 + len(q_audio[i]) / SR + 0.2
        for k in range(COUNTDOWN):
            sfx.append((TICK if k % 2 == 0 else TOCK, cd0 + k))
        rv = cd0 + COUNTDOWN
        sfx.append((DING, rv))
        audio_marks.append((a_audio[i], rv + 0.35))
        end = rv + 0.35 + len(a_audio[i]) / SR + 0.5
        events.append(("question", i, q0, end, cd0, rv))
        t = end
    audio_marks.append((outro, t + 0.1))
    total = t + 0.1 + len(outro) / SR + 0.8
    events.append(("outro", -1, t, total))

    track = np.zeros(int(total * SR) + SR, np.float32)
    for clip, at in audio_marks:
        mix(track, clip * 0.95, at)
    for clip, at in sfx:
        mix(track, clip, at)
    track = np.clip(track, -1, 1)
    wav = os.path.join(R.WORK, "quiz_audio.wav")
    with wave.open(wav, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((track * 32767).astype(np.int16).tobytes())

    # ---- static layers
    hook_lines, hs = wrap_fit(hook.upper(), W - 160, [118, 104, 92, 80], 4)
    hook_img = text_layer(hook_lines, hs, (255, 255, 255, 255), stroke=8, spacing=6)
    hook_bg = box(hook_img.width + 60, hook_img.height + 40, (225, 28, 28, 255), radius=28)
    hook_bg.alpha_composite(hook_img, (30, 20))
    hook_l = to_bgra(hook_bg)
    topic_l = to_bgra(text_layer([f"{topic} QUIZ"], 56, (255, 220, 0, 255), stroke=5))
    keep_l = to_bgra(text_layer(["KEEP SCORE!"], 64, (255, 255, 255, 255), stroke=6))

    qlayers = []
    for i, q in enumerate(qs):
        head = box(360, 86, (255, 205, 0, 255), radius=43)
        paste_center(head, text_layer([f"QUESTION {i + 1}/{n}"], 52, (20, 20, 30, 255)), 180, 43)
        lines, size = wrap_fit(q["q"].upper(), W - 200, [76, 68, 60, 52], 4)
        qt = text_layer(lines, size, (255, 255, 255, 255), stroke=0, spacing=6)
        qbox = box(W - 120, max(250, qt.height + 70), (15, 15, 25, 205), radius=40)
        paste_center(qbox, qt, qbox.width / 2, qbox.height / 2)
        opts = {s: [to_bgra(option_layer(LETTERS[k], o, s)) for k, o in enumerate(q["options"])]
                for s in ("normal", "correct", "wrong")}
        fact = q.get("fact", "")
        fl, fs = wrap_fit(fact.upper(), W - 200, [52, 46, 40], 3) if fact else ([], 0)
        fact_l = to_bgra(text_layer(fl, fs, (255, 225, 0, 255), stroke=5, spacing=4)) if fact else None
        qlayers.append({"head": to_bgra(head), "qbox": to_bgra(qbox), "opts": opts, "fact": fact_l})

    cd_nums = [to_bgra(text_layer([str(k)], 120, (255, 255, 255, 255), stroke=8)) for k in range(COUNTDOWN + 1)]
    out_lines, os_ = wrap_fit((job.get("outro_text") or "COMMENT YOUR SCORE").upper(), W - 160, [120, 100, 84], 3)
    outro_l = to_bgra(text_layer(out_lines, os_, (255, 255, 255, 255), stroke=9, spacing=6))
    score_l = to_bgra(text_layer([f"? / {n}"], 220, (255, 220, 0, 255), stroke=10))

    bg = make_background(job.get("theme", "neon"))
    vig = R.vignette()

    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav, "-filter_complex", "[1:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]",
           "-map", "0:v", "-map", "[a]", "-t", f"{total:.2f}",
           "-c:v", "libx264", "-preset", os.environ.get("X264_PRESET", "veryfast"), "-crf", "21",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
           "-movflags", "+faststart", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def ease_out(x):
        x = min(1.0, max(0.0, x))
        return 1 - (1 - x) ** 3

    nframes = int(math.ceil(total * FPS))
    ei = 0
    for f in range(nframes):
        t = f / FPS
        while ei + 1 < len(events) and t >= events[ei + 1][2]:
            ei += 1
        ev = events[ei]
        frame = cv2.multiply(bg_frame(bg, t), vig, scale=1 / 255.0)

        # topic tag always at the top
        blend(frame, topic_l, W // 2 - topic_l.shape[1] // 2, 190)

        if ev[0] == "intro":
            p = ease_out(t / 0.25)
            blend(frame, hook_l, W // 2 - hook_l.shape[1] // 2, int(620 - 60 * (1 - p)), 1.0)
            if t > 0.5:
                blend(frame, keep_l, W // 2 - keep_l.shape[1] // 2, 620 + hook_l.shape[0] + 50,
                      ease_out((t - 0.5) / 0.2))
        elif ev[0] == "question":
            _, i, q0, end, cd0, rv = ev
            L = qlayers[i]
            lt = t - q0
            slide = ease_out(lt / 0.3)
            blend(frame, L["head"], W // 2 - L["head"].shape[1] // 2, 300)
            blend(frame, L["qbox"], int(60 + (1 - slide) * -W), 410)
            for k in range(4):
                pk = ease_out((lt - 0.12 - 0.08 * k) / 0.3)
                if pk <= 0:
                    continue
                if t >= rv:
                    state = "correct" if k == qs[i]["answer"] else "wrong"
                else:
                    state = "normal"
                lay = L["opts"][state][k]
                x = int(OPT_X + (1 - pk) * W)
                y = OPT_Y[k]
                if state == "correct" and t - rv < 0.25:   # little pop on the right answer
                    y -= int(12 * math.sin(math.pi * (t - rv) / 0.25))
                blend(frame, lay, x, y)
            cx, cy = W // 2, 1560
            if cd0 <= t < rv:
                left = rv - t
                frac = left / COUNTDOWN
                cv2.circle(frame, (cx, cy), 95, (30, 30, 30), -1, cv2.LINE_AA)
                col = (0, 210, 255) if left > 1.5 else (40, 40, 230)
                cv2.ellipse(frame, (cx, cy), (95, 95), -90, 0, int(360 * frac), col, 16, cv2.LINE_AA)
                num = cd_nums[min(COUNTDOWN, int(math.ceil(left)))]
                blend(frame, num, cx - num.shape[1] // 2, cy - num.shape[0] // 2)
            elif t >= rv and L["fact"] is not None:
                blend(frame, L["fact"], W // 2 - L["fact"].shape[1] // 2, 1470,
                      ease_out((t - rv - 0.3) / 0.25))
        else:  # outro
            lt = t - ev[2]
            p = ease_out(lt / 0.3)
            blend(frame, outro_l, W // 2 - outro_l.shape[1] // 2, int(560 - 80 * (1 - p)), p)
            blend(frame, score_l, W // 2 - score_l.shape[1] // 2, 560 + outro_l.shape[0] + 60,
                  ease_out((lt - 0.2) / 0.3))

        # progress bar
        cv2.rectangle(frame, (0, 0), (W, 14), (40, 40, 40), -1)
        cv2.rectangle(frame, (0, 0), (int(W * t / total), 14), (0, 229, 255), -1)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit("ffmpeg failed")
    R.log("quiz done:", out_path, f"{total:.1f}s")
    return total
