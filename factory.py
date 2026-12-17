#!/usr/bin/env python3
"""
Quiz factory: writes fresh multiple-choice quizzes with Gemini (answers checked
with Google Search), turns each into a finished TikTok video, and puts the
videos + their captions in out/ for the GitHub workflow to publish.

Usage:
  python factory.py                 # make QUIZZES_PER_RUN quizzes on random topics
  python factory.py --topic "GTA 6" # make one quiz on this topic
  python factory.py --job jobs/x.json  # render a ready-made quiz file
"""
import argparse
import datetime as dt
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "out")
HISTORY = os.path.join(HERE, "history.json")
TOPICS = os.path.join(HERE, "topics.txt")
MODELS = [m for m in os.environ.get("GEMINI_MODELS", "gemini-flash-latest,gemini-3.5-flash-lite,gemini-flash-lite-latest").split(",") if m]
THEMES = ["neon", "ocean", "fire", "forest"]


def log(*a):
    print("[factory]", *a, flush=True)


# ---------------------------------------------------------------- Gemini
SEARCH_OK = True   # turned off for the rest of the run if the free plan refuses Google Search


def gemini(prompt, search=True, temperature=0.9, max_tokens=8000):
    """Ask Gemini. Tries each free model, with Google Search first and without it as backup."""
    global SEARCH_OK
    key = os.environ.get("GEMINI_API_KEY", "")
    if not key:
        raise SystemExit("GEMINI_API_KEY secret is missing")
    last = None
    for model in MODELS:
        modes = [True, False] if (search and SEARCH_OK) else [False]
        for use_search in modes:
            text = prompt if use_search else prompt + NO_SEARCH_NOTE
            body = {"contents": [{"parts": [{"text": text}]}],
                    "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens}}
            if use_search:
                body["tools"] = [{"google_search": {}}]
            for attempt in range(2):
                req = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                    data=json.dumps(body).encode(), method="POST",
                    headers={"Content-Type": "application/json", "x-goog-api-key": key})
                try:
                    with urllib.request.urlopen(req, timeout=180) as r:
                        data = json.load(r)
                    parts = data["candidates"][0]["content"]["parts"]
                    log(f"gemini ok: {model}, search={'on' if use_search else 'off'}")
                    return "".join(p.get("text", "") for p in parts)
                except urllib.error.HTTPError as e:
                    last = f"{model} search={use_search} HTTP {e.code}: {e.read()[:200]!r}"
                    if e.code == 404:
                        break                      # model gone, try the next one
                    if e.code in (400, 429) and use_search:
                        SEARCH_OK = False          # free plan has no search here; go without
                        break
                except Exception as e:  # noqa
                    last = f"{model}: {e!r}"[:300]
                log("gemini retry:", last)
                time.sleep(15 * (attempt + 1))
    raise RuntimeError("Gemini failed: " + str(last))


NO_SEARCH_NOTE = """

IMPORTANT: you cannot search the web right now. Only use facts that are well established and
have been true for at least a year. Avoid anything about the last 12 months, upcoming releases,
prices, rankings or records that could have changed. When checking, mark ok=false if unsure."""


def extract_json(text):
    m = re.search(r"```(?:json)?\s*(\{.*\}|\[.*\])\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    return json.loads(raw)


# ---------------------------------------------------------------- quiz writing
WRITE_PROMPT = """You write viral TikTok multiple-choice quizzes for the channel "30 seconds twist".
Today is {today}. Topic: {topic}

Use Google Search to make sure every fact is CURRENT and CORRECT as of today. Only use facts you can confirm.

Write ONE quiz with exactly 5 questions about this topic.
- Start easy, get harder. Question 5 should be one most people get wrong.
- Every question must have exactly ONE clearly correct answer and 3 believable wrong answers.
- No trick wording, no opinions, nothing that is disputed, rumored or leaked, nothing that changes daily.
- Questions max 90 characters. Each answer option max 32 characters.
- "fact": a short surprising extra fact shown after the answer, max 60 characters.
- Family-friendly. No violence details, no real crimes, no politics, no religion.
- Hashtags: 3-4 specific ones for this topic (e.g. #gta6 #rockstargames), we add #fyp ourselves.
- Don't repeat these questions we already used: {used}

Return ONLY JSON in a ```json block, like:
```json
{{
  "topic": "GTA 6",
  "hook_text": "Only real GTA 6 fans get 5/5",
  "intro_voice": "Only real GTA 6 fans get all five. Keep score!",
  "questions": [
    {{"q": "What is Lucia's last name?", "correct": "Caminos", "wrong": ["Duval", "Vercetti", "Hampton"], "fact": "Jason's last name is Duval."}}
  ],
  "caption": "Be honest, how many did you get? (max 110 characters)",
  "hashtags": "#quiz #gta6 #trivia #fyp"
}}
```"""

CHECK_PROMPT = """You are a strict fact-checker for a TikTok quiz. Today is {today}.
Use Google Search. For EACH question below, check that the "correct" answer is true right now,
that none of the "wrong" answers could also be considered correct, and that the "fact" is true.

{quiz}

Return ONLY JSON in a ```json block: {{"results": [{{"index": 0, "ok": true, "reason": "short"}}]}}
Mark ok=false if you have ANY doubt."""


def load_history():
    try:
        with open(HISTORY, encoding="utf-8") as f:
            return json.load(f)
    except Exception:  # noqa
        return {"questions": [], "topics": []}


def save_history(h):
    h["questions"] = h["questions"][-600:]
    h["topics"] = h["topics"][-200:]
    with open(HISTORY, "w", encoding="utf-8") as f:
        json.dump(h, f, indent=1, ensure_ascii=False)


def pick_topics(n, history):
    with open(TOPICS, encoding="utf-8") as f:
        topics = [l.strip() for l in f if l.strip() and not l.startswith("#")]
    recent = set(history["topics"][-30:])
    fresh = [t for t in topics if t not in recent] or topics
    random.shuffle(fresh)
    return fresh[:n]


def write_quiz(topic, history):
    today = dt.date.today().strftime("%B %d, %Y")
    used = "; ".join(history["questions"][-80:]) or "none"
    quiz = extract_json(gemini(WRITE_PROMPT.format(today=today, topic=topic, used=used)))
    qs = [q for q in quiz.get("questions", [])
          if q.get("q") and q.get("correct") and len(q.get("wrong", [])) >= 3]
    # fact-check pass
    listing = "\n".join(f"{i}. Q: {q['q']} | correct: {q['correct']} | wrong: {', '.join(q['wrong'][:3])} | fact: {q.get('fact', '')}"
                        for i, q in enumerate(qs))
    try:
        res = extract_json(gemini(CHECK_PROMPT.format(today=today, quiz=listing), temperature=0.1))
        bad = {r["index"] for r in res.get("results", []) if not r.get("ok", False)}
        checked = {r["index"] for r in res.get("results", [])}
        for r in res.get("results", []):
            if not r.get("ok", False):
                log("dropped question", r["index"], "-", r.get("reason", ""))
        qs = [q for i, q in enumerate(qs) if i in checked and i not in bad]
    except Exception as e:  # noqa
        raise RuntimeError(f"fact check failed, skipping quiz: {e}")
    if len(qs) < 4:
        raise RuntimeError(f"only {len(qs)} questions passed the fact check")
    qs = qs[:5]
    n = len(qs)
    questions = []
    for q in qs:
        opts = [q["correct"]] + list(q["wrong"][:3])
        random.shuffle(opts)
        questions.append({"q": q["q"], "options": opts, "answer": opts.index(q["correct"]),
                          "fact": q.get("fact", "")})
    hook = re.sub(r"\b5/5\b", f"{n}/{n}", quiz.get("hook_text") or f"Only real fans get {n}/{n}")
    intro = re.sub(r"\ball five\b", "all " + ["", "one", "two", "three", "four", "five"][n], quiz.get("intro_voice") or "Keep score!")
    return {
        "type": "quiz", "topic": quiz.get("topic", topic), "hook_text": hook, "intro_voice": intro,
        "questions": questions, "narrator": random.choice(["male", "female"]),
        "theme": random.choice(THEMES), "outro_text": "Comment your score",
        "outro_voice": "How many did you get? Comment your score!",
        "caption": plain(quiz.get("caption") or "How many did you get?")[:110],
        "hashtags": fix_hashtags(quiz.get("hashtags") or "#quiz #trivia"),
    }


def plain(text):
    """Keep captions to plain letters so they never turn into weird symbols on phones."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"').replace("\u2014", "-")
    return re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7E]", "", text)).strip()


def fix_hashtags(tags):
    """Clean hashtags, always include #fyp #quiz #trivia, max 6."""
    found = re.findall(r"#\w+", tags)
    out = []
    for t in ["#fyp"] + found + ["#quiz", "#trivia", "#quiztime"]:
        if t.lower() not in [o.lower() for o in out]:
            out.append(t.lower())
    return " ".join(out[:6])


# ---------------------------------------------------------------- main
def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "quiz"


def render_job(job, name):
    sys.path.insert(0, HERE)
    import quiz as Q
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, name + ".mp4")
    Q.render_quiz(job, path)
    with open(os.path.join(OUT, name + ".txt"), "w", encoding="utf-8") as f:
        f.write(f"{plain(job.get('caption', 'How many did you get?'))}\n\n{fix_hashtags(job.get('hashtags', ''))}\n\n"
                "Answers:\n" + "\n".join(f"{i + 1}. {plain(q['options'][q['answer']])}" for i, q in enumerate(job["questions"])))
    log("made", path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--topic", default="")
    ap.add_argument("--job", default="")
    ap.add_argument("--count", type=int, default=int(os.environ.get("QUIZZES_PER_RUN") or 3))
    a = ap.parse_args()
    stamp = dt.datetime.utcnow().strftime("%H%M")

    if a.job:
        with open(a.job, encoding="utf-8") as f:
            job = json.load(f)
        render_job(job, f"{slug(job.get('topic', 'quiz'))}-{stamp}")
        return

    history = load_history()
    topics = [a.topic] if a.topic else pick_topics(a.count, history)
    made = 0
    for i, topic in enumerate(topics):
        try:
            log("writing quiz:", topic)
            job = write_quiz(topic, history)
            render_job(job, f"{i + 1:02d}-{slug(job['topic'])}-{stamp}")
            history["topics"].append(topic)
            history["questions"] += [q["q"] for q in job["questions"]]
            save_history(history)
            made += 1
        except Exception as e:  # noqa
            log("skipped", topic, "-", repr(e)[:400])
    if not made:
        raise SystemExit("no quiz could be made this run")


if __name__ == "__main__":
    main()
