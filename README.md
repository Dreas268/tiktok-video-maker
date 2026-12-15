# 30 Seconds Twist - TikTok quiz factory

Makes multiple-choice quiz videos for TikTok, free, on GitHub.

- **Runs by itself** twice a day (9am and 7pm Antigua time), 3 quizzes each time.
- **Get your videos:** open the **Releases** page of this repository (right side, or `/releases`).
  Each day has its own page. Download the `.mp4` and post it. The `.txt` with the same
  name has the caption, hashtags and answers.
- **Make one now:** Actions tab -> *Quiz factory* -> *Run workflow*. Type a topic (or leave empty).
- **Change topics:** edit `topics.txt` (one topic per line).
- **Quizzes per run:** Settings -> Secrets and variables -> Actions -> Variables -> `QUIZZES_PER_RUN`.

Needs one secret: `GEMINI_API_KEY` (free key from aistudio.google.com).

Files: `factory.py` writes and fact-checks quizzes with Gemini + Google Search,
`quiz.py` draws the quiz video, `render.py` has the voice (Kokoro, Edge as backup) and the story-video editor.
