#!/usr/bin/env python3
"""
3D mystery series: each story has 5 parts, each part 60+ seconds.

Every run makes the NEXT part:
  - no story yet (or the last one finished) -> Gemini writes a new 5-part story (series/<slug>/bible.json)
  - renders that part's 3D shots with Blender (town3d.py)
  - edits the video with voice + word captions (render.py)
  - writes out/<name>.mp4 + .txt and moves series/state.json to the next part
"""
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import factory  # noqa: E402  (Gemini helper, hashtag/caption cleaners)

SDIR = os.path.join(HERE, "series")
STATE = os.path.join(SDIR, "state.json")
OUT = os.path.join(HERE, "out")
PARTS = 5
MIN_WORDS, MAX_WORDS = 185, 220
SHOT_TYPES = ["wide_street", "aerial", "house", "town_hall", "store", "hill_house",
              "closeup", "medium", "two_shot", "poster"]
EXPRESSIONS = ["neutral", "shocked", "scared", "worried", "angry", "happy", "sad", "suspicious", "blink"]
HAIR = ["short", "messy", "long", "curly", "bald"]


def log(*a):
    print("[series]", *a, flush=True)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)


BIBLE_PROMPT = """You are the head writer of a viral TikTok mystery SERIES told by a narrator over simple 3D
blocky-character animation (like a cozy-creepy small town mystery). Write ONE brand-new story in exactly 5 parts.

THE SET (the only places we can show): one small American town with a main street of houses,
a town hall with a flagpole, a hardware/general store, telephone poles where posters get stuck,
a lonely house on the hill, sidewalks, porches, a crosswalk. Time of day: dusk or night.

RULES
- Invent an ORIGINAL town name and an ORIGINAL central mystery. Do NOT use "Bell Hollow", missing posters
  as the main idea, or any names from the example below - the example only shows the format.
- Original, PG-13, cozy-creepy MYSTERY. No gore, no violence shown, no weapons, no harm to children,
  no real people, no brands. Anyone who goes missing is an adult. Keep it eerie, not graphic.
- Told in third person by a calm, tense narrator ("In this town, the posters go up the night before...").
- Each part: 190-215 words (MUST be 60+ seconds spoken). Count carefully.
- Part 1 opens with a hook in the very first sentence. Every part ends on a cliffhanger, except part 5
  which reveals the twist and closes the mystery with one last eerie line.
- Each part starts with a one-line "previously" only from part 2 on (max 12 words).
- 3-4 recurring characters with names. Mysterious clues that pay off in part 5.

SHOTS: split every part's script into 11-15 shots. Each shot covers 1-2 sentences (the shot "text" pieces,
joined in order, must equal the script exactly). For each shot choose:
- "type": one of {types}
  (closeup/medium need "character"; two_shot needs "character" and "character2"; poster needs "prop_text")
- "expression" (and "expression2" for two_shot): one of {expr}
- "prop_text" for poster: 2-4 short lines separated by "|" for a notice/flyer/sign that is a clue in YOUR story
Mix shot types like a film: start with something striking, use closeups for reactions, posters for clues.

CHARACTER LOOKS: for each character give skin (hex), hair (hex), hair_style (one of {hair}),
shirt (hex), pants (hex), and optional hood true/false. Make them easy to tell apart.

Return ONLY JSON in a ```json block:
```json
{{
 "title": "<STORY TITLE>",
 "town": "<ORIGINAL TOWN NAME>",
 "time": "dusk",
 "store_name": "<SHOP NAME IN CAPS>",
 "poster_text": "<LINE 1>|<LINE 2>|<LINE 3>",
 "characters": {{"<id>": {{"name": "<Name>", "role": "<role in town>", "skin": "#e0b48a", "hair": "#a8441f",
                 "hair_style": "long", "shirt": "#b45f6d", "pants": "#4a5f7a", "hood": false}}}},
 "parts": [
  {{"part": 1, "title": "<part title>", "hook_text": "<MAX 8 WORDS, CAPS>",
    "script": "<190-215 words>", "caption": "<debate question, max 100 chars>",
    "hashtags": "#mystery #storytime #series",
    "shots": [{{"text": "<script piece>", "type": "poster", "prop_text": "<LINE 1>|<LINE 2>"}},
              {{"text": "<script piece>", "type": "closeup", "character": "<id>", "expression": "shocked"}}]}}
 ]
}}
```
Stories we already did (don't repeat): {used}"""

FIX_PROMPT = """This is part {n} of a TikTok mystery series. The script is {words} words but must be 190-215 words
(60+ seconds). Rewrite it to 195-210 words, same story beats, same ending, and re-split it into 11-15 shots
using the same shot format. Characters available: {chars}. Shot types: {types}. Expressions: {expr}.
Return ONLY the part as JSON in a ```json block with keys part, title, hook_text, script, caption, hashtags, shots.

{part}"""


def words(s):
    return len(re.findall(r"\S+", s or ""))


def clean_part(p, chars):
    cids = list(chars)
    shots = []
    for s in p.get("shots", []):
        t = s.get("type") if s.get("type") in SHOT_TYPES else "wide_street"
        sh = {"text": (s.get("text") or "").strip(), "type": t,
              "expression": s.get("expression") if s.get("expression") in EXPRESSIONS else "worried"}
        if t in ("closeup", "medium", "two_shot"):
            sh["character"] = s.get("character") if s.get("character") in chars else cids[0]
        if t == "two_shot":
            c2 = s.get("character2") if s.get("character2") in chars else None
            sh["character2"] = c2 or next((c for c in cids if c != sh["character"]), cids[0])
            sh["expression2"] = s.get("expression2") if s.get("expression2") in EXPRESSIONS else "neutral"
        if t == "poster":
            sh["prop_text"] = s.get("prop_text") or "MISSING|LAST SEEN FRIDAY"
        if sh["text"]:
            shots.append(sh)
    # the shots must cover the whole script; if they don't, fall back to splitting the script ourselves
    joined = " ".join(s["text"] for s in shots)
    if words(joined) < words(p["script"]) * 0.9 or len(shots) < 6:
        sents = re.split(r"(?<=[.!?])\s+", p["script"].strip())
        old = shots or [{"type": "wide_street", "expression": "worried"}]
        shots = []
        for i in range(0, len(sents), 2):
            base = dict(old[min(len(old) - 1, len(shots))])
            base["text"] = " ".join(sents[i:i + 2])
            shots.append(base)
    p["shots"] = shots
    return p


def write_bible(used):
    prompt = BIBLE_PROMPT.format(types=", ".join(SHOT_TYPES), expr=", ".join(EXPRESSIONS),
                                 hair=", ".join(HAIR), used="; ".join(used) or "none")
    bible = factory.extract_json(factory.gemini(prompt, search=False, temperature=1.0, max_tokens=30000))
    chars = {}
    for cid, c in (bible.get("characters") or {}).items():
        cid = re.sub(r"[^a-z0-9]", "", cid.lower()) or f"c{len(chars)}"
        c["hair_style"] = c.get("hair_style") if c.get("hair_style") in HAIR else "short"
        for k, d in (("skin", "#e0b48a"), ("hair", "#4a3020"), ("shirt", "#7a9a2e"), ("pants", "#3b4a6b")):
            if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get(k, ""))):
                c[k] = d
        chars[cid] = c
    bible["characters"] = chars
    bible["time"] = os.environ.get("SERIES_TIME") or "dusk"   # dusk looks best so far
    parts = sorted(bible.get("parts", []), key=lambda p: p.get("part", 0))[:PARTS]
    if len(parts) < PARTS:
        raise RuntimeError(f"Gemini wrote only {len(parts)} parts")
    fixed = []
    for i, p in enumerate(parts):
        p["part"] = i + 1
        for _ in range(2):
            n = words(p.get("script"))
            if MIN_WORDS <= n <= MAX_WORDS + 25:
                break
            log(f"part {i + 1} is {n} words, asking for a {MIN_WORDS}-{MAX_WORDS} word version")
            p = factory.extract_json(factory.gemini(FIX_PROMPT.format(
                n=i + 1, words=n, chars=", ".join(chars), types=", ".join(SHOT_TYPES),
                expr=", ".join(EXPRESSIONS), part=json.dumps(p, ensure_ascii=False)), search=False, temperature=0.7))
            p["part"] = i + 1
        fixed.append(clean_part(p, chars))
    bible["parts"] = fixed
    return bible


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "story"


def make_part(bible, n, sdir):
    part = bible["parts"][n - 1]
    work = os.environ.get("WORK_DIR", os.path.join(HERE, "work"))
    shots_dir = os.path.join(work, f"shots_p{n}")
    cfg = {k: bible.get(k) for k in ("town", "time", "store_name", "poster_text", "characters")}
    cfg["seed"] = sum(map(ord, bible["title"])) % 1000
    cfg["shots"] = [dict(s, id=f"s{i:02d}") for i, s in enumerate(part["shots"])]
    cfg_path = os.path.join(work, f"shots_p{n}.json")
    os.makedirs(work, exist_ok=True)
    save(cfg_path, cfg)
    log(f"rendering {len(cfg['shots'])} 3D shots for part {n}")
    py3d = os.environ.get("BPY_PYTHON") or sys.executable
    subprocess.run([py3d, os.path.join(HERE, "town3d.py"), cfg_path, shots_dir], check=True)

    import render as R
    last = n == PARTS
    job = {
        "id": n, "script": part["script"],
        "narrator": bible.get("narrator", "male"),
        "scenes": [{"text": s["text"], "image_path": os.path.join(shots_dir, f"s{i:02d}.png")}
                   for i, s in enumerate(part["shots"])],
        "hook_text": part.get("hook_text") or bible["title"],
        "part_label": f"PART {n}/{PARTS}",
        "caption_words": 2,
        "darken": 1.0,
        "min_seconds": 61,
        "cta": "THE END. COMMENT YOUR THEORY" if last else f"FOLLOW FOR PART {n + 1}",
        "tag": bible["title"].upper(),
    }
    os.makedirs(OUT, exist_ok=True)
    name = f"{slug(bible['title'])}-part{n}"
    total = R.render(job, os.path.join(OUT, name + ".mp4"))
    caption = factory.plain(part.get("caption") or f"{bible['title']} - Part {n}")
    tags = factory.fix_hashtags((part.get("hashtags") or "") + " #mystery #storytime #series #part" + str(n))
    with open(os.path.join(OUT, name + ".txt"), "w", encoding="utf-8") as f:
        f.write(f"{bible['title']} - Part {n}/{PARTS}\n\n{caption}\n\n{tags}\n")
    log(f"made {name}.mp4 ({total:.1f}s)")


def main():
    state = load(STATE, {"current": None, "part": 1, "done": []})
    if not state.get("current") or state.get("part", 1) > PARTS:
        bible = write_bible(state.get("done", []))
        s = slug(bible["title"])
        save(os.path.join(SDIR, s, "bible.json"), bible)
        state = {"current": s, "part": 1, "done": state.get("done", []) + [bible["title"]]}
        save(STATE, state)
        log("new story:", bible["title"])
    sdir = os.path.join(SDIR, state["current"])
    bible = load(os.path.join(sdir, "bible.json"), None)
    count = int(os.environ.get("PARTS_PER_RUN", "1"))
    for _ in range(count):
        if state["part"] > PARTS:
            break
        make_part(bible, state["part"], sdir)
        state["part"] += 1
        save(STATE, state)


if __name__ == "__main__":
    main()
