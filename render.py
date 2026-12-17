#!/usr/bin/env python3
"""
TikTok drama-story video editor.

Takes one story (job.json) and makes a finished 1080x1920 MP4:
  - big hook text on screen from the very first frame
  - natural voice (Kokoro, falls back to Microsoft Edge voices)
  - word-by-word captions, the spoken word highlighted
  - AI scene pictures with smooth zooms/pans and quick cuts every ~3 seconds
  - progress bar + "what would YOU do?" call to action at the end

Usage:  python render.py job.json out.mp4
"""
import asyncio
import json
import math
import os
import random
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
from PIL import ImageFont

W, H, FPS = 1080, 1920, 30
HERE = os.path.dirname(os.path.abspath(__file__))
FONT_DIR = os.path.join(HERE, "fonts")
FONT_FILE = os.path.join(FONT_DIR, "Anton-Regular.ttf")
FONT_NAME = "Anton"
WORK = os.environ.get("WORK_DIR", os.path.join(HERE, "work"))

KOKORO_VOICES = {"female": "af_heart", "male": "am_michael"}
EDGE_VOICES = {"female": "en-US-AriaNeural", "male": "en-US-AndrewNeural"}

PICTURE_STYLE = ("cinematic realistic photograph, dramatic moody lighting, emotional "
                 "expressions, shallow depth of field, film still, vertical composition, "
                 "no text, no words, no letters, no watermark")


def log(*a):
    print("[render]", *a, flush=True)


# ---------------------------------------------------------------- voice
def clean_word(w):
    return re.sub(r"[^\w']", "", w.lower())


def words_from_text(text):
    return [w for w in re.findall(r"\S+", text)]


_KOKORO = None


def tts_kokoro(text, narrator, wav_path):
    global _KOKORO
    from kokoro import KPipeline  # heavy import, only when used
    import soundfile as sf
    voice = os.environ.get("KOKORO_VOICE_" + narrator.upper(), KOKORO_VOICES[narrator])
    speed = float(os.environ.get("VOICE_SPEED", "1.12"))
    if _KOKORO is None:              # load the voice model once, reuse for every line
        _KOKORO = KPipeline(lang_code="a")
    pipe = _KOKORO
    audio_parts, words, offset = [], [], 0.0
    for result in pipe(text, voice=voice, speed=speed, split_pattern=r"\n+"):
        audio = result.audio
        if audio is None:
            continue
        audio = audio.cpu().numpy() if hasattr(audio, "cpu") else np.asarray(audio)
        for tok in (result.tokens or []):
            if not re.search(r"\w", tok.text or ""):
                continue
            s, e = tok.start_ts, tok.end_ts
            words.append([tok.text, None if s is None else s + offset,
                          None if e is None else e + offset])
        audio_parts.append(audio)
        offset += len(audio) / 24000.0
    if not audio_parts:
        raise RuntimeError("kokoro produced no audio")
    sf.write(wav_path, np.concatenate(audio_parts), 24000)
    return words, offset


async def _edge(text, voice, mp3_path):
    import edge_tts
    try:
        com = edge_tts.Communicate(text, voice, rate="+10%", boundary="WordBoundary")
    except TypeError:  # older edge-tts
        com = edge_tts.Communicate(text, voice, rate="+10%")
    words = []
    with open(mp3_path, "wb") as f:
        async for chunk in com.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                s = chunk["offset"] / 1e7
                words.append([chunk["text"], s, s + chunk["duration"] / 1e7])
    return words


def tts_edge(text, narrator, wav_path):
    mp3 = wav_path.replace(".wav", ".mp3")
    words = asyncio.run(_edge(text, EDGE_VOICES[narrator], mp3))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", mp3, "-ar", "24000", wav_path],
                   check=True)
    return words, audio_duration(wav_path)


def audio_duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", path], capture_output=True, text=True)
    return float(out.stdout.strip())


def fill_missing_times(words, total):
    """Give every word a start/end. Missing ones are spread by letter count."""
    if not words:
        return words
    n = len(words)
    i = 0
    while i < n:
        if words[i][1] is not None and words[i][2] is not None:
            i += 1
            continue
        j = i
        while j < n and (words[j][1] is None or words[j][2] is None):
            j += 1
        t0 = words[i - 1][2] if i > 0 else 0.0
        t1 = words[j][1] if j < n else total
        lens = [max(1, len(words[k][0])) for k in range(i, j)]
        tot = float(sum(lens))
        t = t0
        for k, ln in zip(range(i, j), lens):
            d = (t1 - t0) * ln / tot
            words[k][1], words[k][2] = t, t + d
            t += d
        i = j
    return words


def make_voice(text, narrator, wav_path):
    engine = os.environ.get("VOICE_ENGINE", "kokoro")
    order = ["kokoro", "edge"] if engine == "kokoro" else ["edge", "kokoro"]
    if engine == "silent":
        order = []
    for eng in order:
        try:
            log("voice:", eng)
            words, dur = (tts_kokoro if eng == "kokoro" else tts_edge)(text, narrator, wav_path)
            if words:
                return fill_missing_times(words, dur), dur
        except (Exception, SystemExit) as ex:  # noqa  (kokoro can call sys.exit on a failed download)
            log("voice engine", eng, "failed:", repr(ex)[:300])
    # last resort / test mode: silent track with estimated timing
    words = [[w, None, None] for w in words_from_text(text)]
    dur = max(1.0, len(words) / 2.8)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", str(dur), wav_path], check=True)
    return fill_missing_times(words, dur), dur


# ---------------------------------------------------------------- pictures
def picture_prompt(scene):
    terms = ", ".join(scene.get("searchTerms") or [])
    return f"{terms}. Scene: {scene.get('text', '')}. {PICTURE_STYLE}"


def fetch_picture(i, scene, seed, out_path):
    if scene.get("image_path") and os.path.exists(scene["image_path"]):
        return scene["image_path"]
    url = ("https://image.pollinations.ai/prompt/" + urllib.parse.quote(picture_prompt(scene)) +
           f"?width=768&height=1344&seed={seed + i}&nologo=true&model=flux")
    key = os.environ.get("POLLINATIONS_KEY", "")
    import time
    for attempt in range(4):
        if attempt:
            time.sleep(15 * attempt)   # free picture service: be patient between tries
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tiktok-video-maker"})
            if key:
                req.add_header("Authorization", "Bearer " + key)
            with urllib.request.urlopen(req, timeout=150) as r:
                data = r.read()
            img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
            if img is not None:
                cv2.imwrite(out_path, img)
                return out_path
        except Exception as ex:  # noqa
            log(f"picture {i} attempt {attempt + 1} failed:", repr(ex)[:200])
    return None


def fallback_picture(i):
    rng = np.random.default_rng(i)
    top = np.array(rng.integers(20, 70, 3), np.float32)
    bot = np.array(rng.integers(0, 25, 3), np.float32)
    g = np.linspace(0, 1, H, dtype=np.float32)[:, None, None]
    img = ((top * (1 - g) + bot * g) * np.ones((H, W, 3), np.float32)).astype(np.uint8)
    # soft "bokeh" lights so motion is still visible when a picture is missing
    small = np.zeros((H // 4, W // 4, 3), np.uint8)
    for _ in range(14):
        c = tuple(int(v) for v in rng.integers(60, 200, 3))
        cv2.circle(small, (int(rng.integers(0, W // 4)), int(rng.integers(0, H // 4))),
                   int(rng.integers(10, 45)), c, -1, cv2.LINE_AA)
    small = cv2.GaussianBlur(small, (0, 0), 9)
    return cv2.add(img, cv2.resize(small, (W, H)) // 2)


def cover(img):
    h, w = img.shape[:2]
    s = max(W / w, H / h)
    img = cv2.resize(img, (math.ceil(w * s), math.ceil(h * s)), interpolation=cv2.INTER_AREA
                     if s < 1 else cv2.INTER_CUBIC)
    h, w = img.shape[:2]
    y, x = (h - H) // 2, (w - W) // 2
    return img[y:y + H, x:x + W].copy()


# ---------------------------------------------------------------- timeline
def scene_times(scenes, words, total):
    """Each scene starts when its first word is spoken."""
    counts = [len(words_from_text(s.get("text", ""))) for s in scenes]
    tot = sum(counts) or 1
    nw = len(words)
    starts, k = [], 0
    for c in counts:
        idx = min(int(round(k * nw / tot)), nw - 1)
        starts.append(0.0 if not starts else words[idx][1])
        k += c
    ends = starts[1:] + [total]
    return list(zip(starts, ends))


def build_shots(times, rng):
    shots = []  # (scene_index, start, end, motion, variant)
    motions = ["zoom_in", "pan_right", "zoom_out", "pan_left", "zoom_in_tilt"]
    m = 0
    for si, (t0, t1) in enumerate(times):
        n = max(1, math.ceil((t1 - t0) / 3.2))
        for k in range(n):
            a = t0 + (t1 - t0) * k / n
            b = t0 + (t1 - t0) * (k + 1) / n
            shots.append((si, a, b, motions[m % len(motions)], k))
            m += 1
    return shots


def ease(x):
    return x * x * (3 - 2 * x)


def shot_matrix(motion, variant, p, punch):
    """2x3 affine for a frame. p = 0..1 progress through the shot."""
    p = ease(p)
    base = 1.08 + 0.06 * (variant % 3)          # each cut in a scene frames it differently
    if motion == "zoom_in":
        s, dx, dy = base + 0.12 * p, 0, 0
    elif motion == "zoom_out":
        s, dx, dy = base + 0.12 * (1 - p), 0, 0
    elif motion == "pan_right":
        s, dx, dy = base + 0.04, -40 + 80 * p, 0
    elif motion == "pan_left":
        s, dx, dy = base + 0.04, 40 - 80 * p, 0
    else:
        s, dx, dy = base + 0.10 * p, 0, -30 + 60 * p
    s += punch
    off = [(0, 0), (-50, -60), (50, 70)][variant % 3]
    cx, cy = W / 2 + off[0], H / 2 + off[1]
    M = np.array([[s, 0, W / 2 - s * cx + dx],
                  [0, s, H / 2 - s * cy + dy]], np.float32)
    return M


# ---------------------------------------------------------------- captions (ASS)
def ass_time(t):
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("\\", "").replace("{", "(").replace("}", ")")


def wrap(text, size, max_w):
    font = ImageFont.truetype(FONT_FILE, size)
    lines, cur = [], ""
    for w in text.split():
        t = (cur + " " + w).strip()
        if font.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def caption_groups(words, max_words=3):
    groups, cur = [], []
    for i, w in enumerate(words):
        cur.append(i)
        txt = " ".join(words[j][0] for j in cur)
        if len(cur) >= max_words or re.search(r"[.,!?;:]$", w[0]) or len(txt) > 13:
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


def build_ass(words, total, hook, cta, path, tag="FICTIONAL STORY", part_label="", max_words=3):
    hdr = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{FONT_NAME},120,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,1,0,1,9,4,5,60,60,0
Style: Hook,{FONT_NAME},112,&H00FFFFFF,&H00FFFFFF,&H001C1CE0,&H001C1CE0,0,0,0,0,100,100,1,0,3,18,0,8,70,70,0
Style: Cta,{FONT_NAME},84,&H0000E5FF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,1,0,1,7,3,8,70,70,0
Style: Tag,{FONT_NAME},34,&H40FFFFFF,&H00FFFFFF,&H80000000,&H00000000,0,0,0,0,100,100,2,0,1,2,0,8,60,60,0
Style: Part,{FONT_NAME},58,&H0000E5FF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,2,0,1,5,2,8,60,60,0

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    # small honest label, top
    ev.append(f"Dialogue: 0,{ass_time(0)},{ass_time(total)},Tag,,0,0,0,,{{\\pos({W//2},150)}}{ass_escape(tag)}")
    if part_label:
        ev.append(f"Dialogue: 0,{ass_time(0)},{ass_time(total)},Part,,0,0,0,,{{\\pos({W//2},200)}}{ass_escape(part_label)}")

    # hook: on screen from frame 0
    hook_end = 3.0
    m = re.search(r"[.!?]", " ".join(w[0] for w in words))
    if words:
        for w in words:
            if re.search(r"[.!?]$", w[0]):
                hook_end = max(3.0, min(w[2] + 0.4, 6.5))
                break
    hook_lines = wrap(hook.upper(), 112, W - 160)
    hook_txt = "\\N".join(ass_escape(l) for l in hook_lines[:5])
    ev.append(f"Dialogue: 2,{ass_time(0)},{ass_time(hook_end)},Hook,,0,0,0,,"
              f"{{\\pos({W//2},330)\\fad(0,200)\\t(0,120,\\fscx104\\fscy104)\\t(120,240,\\fscx100\\fscy100)}}{hook_txt}")

    # word-by-word captions
    groups = caption_groups(words, max_words)
    for gi, g in enumerate(groups):
        g_end = words[g[-1]][2]
        if gi + 1 < len(groups):
            nxt = words[groups[gi + 1][0]][1]
            if nxt - g_end < 0.35:
                g_end = nxt
        for pos, wi in enumerate(g):
            s = words[wi][1]
            e = words[g[pos + 1]][1] if pos + 1 < len(g) else g_end
            if e <= s:
                continue
            parts = []
            for wj in g:
                t = ass_escape(words[wj][0].upper())
                if wj == wi:
                    parts.append("{\\c&H0000E5FF&\\fscx112\\fscy112}" + t + "{\\c&H00FFFFFF&\\fscx100\\fscy100}")
                else:
                    parts.append(t)
            pop = "\\t(0,80,\\fscx106\\fscy106)\\t(80,160,\\fscx100\\fscy100)" if pos == 0 else ""
            ev.append(f"Dialogue: 1,{ass_time(s)},{ass_time(e)},Cap,,0,0,0,,"
                      f"{{\\pos({W//2},{int(H*0.60)}){pop}}}" + " ".join(parts))

    # call to action over the last ~3.5 s
    if cta:
        cta_lines = wrap(cta.upper(), 84, W - 180)
        ev.append(f"Dialogue: 2,{ass_time(max(0, total - 3.5))},{ass_time(total)},Cta,,0,0,0,,"
                  f"{{\\pos({W//2},330)\\fad(150,0)}}" + "\\N".join(ass_escape(l) for l in cta_lines[:3]))

    with open(path, "w", encoding="utf-8") as f:
        f.write(hdr + "\n".join(ev) + "\n")


# ---------------------------------------------------------------- render
def vignette(level=0.82):
    y, x = np.ogrid[:H, :W]
    d = np.sqrt(((x - W / 2) / (W * 0.75)) ** 2 + ((y - H / 2) / (H * 0.70)) ** 2)
    v = np.clip(1.0 - 0.55 * d ** 2, 0.35, 1.0) * level   # darken a bit for readable text
    v = (v * 255).astype(np.uint8)
    return cv2.merge([v, v, v])


def render(job, out_path):
    os.makedirs(WORK, exist_ok=True)
    rng = random.Random(job.get("id", 0))
    script = job["script"].strip()
    narrator = "male" if str(job.get("narrator", "female")).lower().startswith("m") else "female"
    scenes = job.get("scenes") or [{"text": script, "searchTerms": []}]
    hook = (job.get("hook_text") or job.get("hook") or job.get("title") or "").strip()
    cta = job.get("cta", "What would YOU do? Comment below")

    wav = os.path.join(WORK, "voice.wav")
    words, total = make_voice(script, narrator, wav)
    min_s = float(job.get("min_seconds", 0))
    if min_s and total + 0.6 < min_s and os.environ.get("VOICE_ENGINE", "kokoro") != "silent":
        speed = float(os.environ.get("VOICE_SPEED", "1.12"))
        os.environ["VOICE_SPEED"] = str(max(0.9, round(speed * (total + 0.6) / min_s, 3)))
        log(f"voice was {total:.1f}s, re-recording slower at {os.environ['VOICE_SPEED']}")
        words, total = make_voice(script, narrator, wav)
        os.environ["VOICE_SPEED"] = str(speed)
    total = max(total, words[-1][2] if words else 0) + 0.6
    if min_s:
        total = max(total, min_s)   # hold the ending card if it's still a little short
    log(f"voice ready: {total:.1f}s, {len(words)} words")

    seed = int(job.get("seed", rng.randint(1, 900000)))
    with ThreadPoolExecutor(int(os.environ.get("PICTURE_WORKERS", "1"))) as ex:
        paths = list(ex.map(lambda a: fetch_picture(a[0], a[1], seed, os.path.join(WORK, f"scene_{a[0]:02d}.jpg")),
                            enumerate(scenes)))
    pics = []
    for i, p in enumerate(paths):
        img = cv2.imread(p) if p else None
        pics.append(cover(img) if img is not None else fallback_picture(i))
    log("pictures ready:", sum(1 for p in paths if p), "of", len(scenes))

    times = scene_times(scenes, words, total)
    shots = build_shots(times, rng)
    ass = os.path.join(WORK, "captions.ass")
    build_ass(words, total, hook, cta, ass, tag=job.get("tag", "FICTIONAL STORY"),
              part_label=job.get("part_label", ""), max_words=int(job.get("caption_words", 3)))

    vig = vignette(float(job.get("darken", 0.82)))
    nframes = int(math.ceil(total * FPS))
    cmd = ["ffmpeg", "-y", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-i", wav,
           "-filter_complex", f"[0:v]ass={ass}:fontsdir={FONT_DIR}[v];"
                              f"[1:a]loudnorm=I=-14:TP=-1.5:LRA=11,apad[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{total:.2f}",
           "-c:v", "libx264", "-preset", os.environ.get("X264_PRESET", "veryfast"), "-crf", "21",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "44100",
           "-movflags", "+faststart", out_path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    si = 0
    bar_y = 14
    for f in range(nframes):
        t = f / FPS
        while si + 1 < len(shots) and t >= shots[si + 1][1]:
            si += 1
        sc, a, b, motion, variant = shots[si]
        p = min(1.0, max(0.0, (t - a) / max(0.01, b - a)))
        since = t - a
        punch = 0.05 * max(0.0, 1 - since / 0.18) if si > 0 else 0.0
        M = shot_matrix(motion, variant, p, punch)
        frame = cv2.warpAffine(pics[sc], M, (W, H), flags=cv2.INTER_LINEAR,
                               borderMode=cv2.BORDER_REFLECT)
        frame = cv2.multiply(frame, vig, scale=1 / 255.0)
        if si > 0 and since < 0.07 and variant == 0:          # tiny flash on a new scene
            frame = cv2.addWeighted(frame, 0.55, np.full_like(frame, 255), 0.45, 0)
        # progress bar
        cv2.rectangle(frame, (0, 0), (W, bar_y), (40, 40, 40), -1)
        cv2.rectangle(frame, (0, 0), (int(W * t / total), bar_y), (0, 229, 255), -1)
        proc.stdin.write(frame.tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit("ffmpeg failed")
    log("done:", out_path, f"{total:.1f}s")
    return total


if __name__ == "__main__":
    job_path, out = sys.argv[1], sys.argv[2]
    with open(job_path, encoding="utf-8") as f:
        job = json.load(f)
    if isinstance(job.get("scenes"), str):
        job["scenes"] = json.loads(job["scenes"])
    if not job.get("scenes") and job.get("scenes_json"):
        job["scenes"] = json.loads(job["scenes_json"])
    if job.get("type") == "quiz":
        import quiz
        quiz.render_quiz(job, out)
    else:
        render(job, out)
