# News Savy: the daily world news videos

One command makes the long bulletin (8 to 20 minutes, 1920×1080) and the daily reel (1080×1920) with five news posts, all from the last hours of world news.

```bash
python3 generate.py                      # the long bulletin and the reel with its posts, side by side
python3 generate.py long --hours 24      # only the bulletin (12 hours by default)
python3 generate.py long --redo ID       # voice and render an existing bulletin again
python3 generate.py short                # only the reel and posts
python3 generate.py short --redo TAG     # render a reel and its posts again
python3 generate.py review TAG           # download and review a finished release, for example after a restart
python3 generate.py short --story F      # render the hand-written story shorts/stories/F
```

Everything is stored in the GitHub release: `bulletin-<id>` for the long video, `news-<date>-<time>` for the reel. A copy lands in `output/<release>/`.

## Who does what

| Step | Long bulletin | Reel and posts | Where |
|---|---|---|---|
| Scrape | `news_24h/scripts/news_24h.py` | `shorts/pipeline/scrape.py` | GitHub / this computer |
| Rank, write, choose pictures | **ChatGPT** by the rules in `news_24h/DESK.md` | **ChatGPT**, through `shorts/pipeline/write.py` | this computer |
| Check facts and format | `desk_open.py build`, `verify_dossier.py` | the checks in `write.py` | this computer |
| Voice | Microsoft neural voice (`voice_open.py`) | Kokoro, open source (`audio.py`) | GitHub |
| Render | `render_bulletin.py`, `package_youtube.py` | `build.py`, `posts.py`, `render.mjs` | GitHub |
| Last look | **ChatGPT** writes `CODEX_REVIEW.md` | the same | this computer |
| Upload | by hand | by hand | |

If codex cannot write (usage limit, no login), an open model on GitHub writes that day's script: Gemma 4 for the bulletin, Qwen 3.5 for the reel. The program says so.

The ChatGPT login stays on this computer. Never put it into this public repository, not even as a secret.

## Set up a computer or server

Needs Python 3.13, `git`, `ffmpeg`, the GitHub CLI and Codex. No graphics card; the heavy work is on GitHub.

```bash
gh auth login && codex login
python3 -m venv .venv && .venv/bin/pip install -r shorts/requirements.txt   # enough to run generate.py
```

`CODEX_MODEL` chooses another ChatGPT model than the one in `codex.py`. To develop the scraper or the long renderer locally, install `requirements.txt` and the system tools it names.

## Change things

GitHub builds what is on `main`, so commit and push after a change.

| I want to change | Edit |
|---|---|
| News sources | `news_24h/sources/feeds_24h.json` (stop one with `"enabled": false` and a `disabled_reason`), `shorts/sources.json`, `shorts/accounts.json` |
| Rules for the long script | `news_24h/DESK.md`; story counts and length also in `scripts/verify_dossier.py` and `desk_open.py` |
| Rules for the reel | the prompts in `shorts/pipeline/write.py` |
| What the last look checks | `REVIEW` in `generate.py` |
| Pronunciation | `news_24h/sources/lexicon_ne.json`, `say` in `shorts/channel.json` |
| Voice | `NEWS_EDGE_VOICE` and `TONES` in `voice_open.py`; `voice` in `shorts/channel.json` |
| Colours and brand | top of `render_bulletin.py`; `shorts/channel.json`, `shorts/engine/post.html` |
| Music of the bulletin | the one MP3 in `bgm/` and the `BGM_*` cut points in `render_bulletin.py`, which are measured for it |

More about the reel: [`shorts/README.md`](shorts/README.md).

## Tests

```bash
.venv/bin/python -m unittest discover -s tests
.venv/bin/python -m unittest discover -s news_24h/tests
cd shorts && ../.venv/bin/python -m pytest -q
```

## How a bulletin travels

1. `daily-bulletin.yml` with `desk=codex` scrapes, checks the files, and stores the material as `dossier.tgz` in the release `bulletin-<id>`. Git keeps only the day's story list (`facts/breaking_24h_segmented.json`), so that the next three days do not repeat a story.
2. `generate.py` fetches it, ChatGPT writes `production/written.json`, the checks answer until it passes, and the dossier goes back into the release.
3. `daily-bulletin.yml` with `date=<id>` voices and renders it, and adds the video, title, description and thumbnail to the release.

`production/storyboard.json` is the contract between script, voice and picture: a list of beats with `narration_text_ne`, `visual_type`, `asset_ref`, lower thirds and `audio_cue`. Field names keep an old `_ne` suffix; the text is English.

| Problem | Do |
|---|---|
| A build failed | `gh run view <run> --log-failed` |
| `edge-tts failed` | The voice service was busy: `python3 generate.py long --redo <id>` |
| Voice fine, render failed | `gh workflow run daily-bulletin.yml -f date=<id> -f audio_run=<run>` |
| The render runs out of memory | Keep it on `ubuntu-24.04`: ffmpeg 8.0 on newer images needs 15 GB |

## Before you publish

Read `CODEX_REVIEW.md` and watch the video. Clips and photos belong to their publishers; a credit is not permission. Set YouTube's *Altered or synthetic content* to **Yes**, because the voices are synthetic. Everything in this repository and its releases is public.
