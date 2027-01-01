#!/usr/bin/env python3
"""News desk: the day's world stories -> English storyboard, narration and brief, ranked by impact.
Field and file names keep their old _ne suffix: they are the contract between the steps.

desk_open.py plan  <dossier>                  CPU. The day's candidate stories, one writing task each with its nations
                                               and visuals -> production/plan.json (+ PDF page PNGs).
desk_open.py write <dossier> --model M.gguf   An open LLM (llama.cpp) first ranks the candidates by impact on the world, then
                                               writes the chosen ones under fact guards -> production/storyboard.json,
                                               narration_script_ne.txt, DAILY_BRIEF_NE.md. Same contract
                                               verify_dossier.py --mode daily_news checks (programme_checks).
desk_open.py build <dossier>                  Checks and builds the same files from production/written.json, a script
                                               written by an editor: {"order": [story_id, ...], "stories": {story_id: fields}}.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE.parent / "scripts"))
from verify_dossier import DEPTH, MAX_PER_NATION, MAX_STORIES, SECONDS, SENTENCE_END, VALUE_KINDS, VICTIMS  # noqa: E402  one source for the format
NATIONS = json.loads((HERE / "sources/nations.json").read_text(encoding="utf-8"))   # iso -> name, then the words that point to it
NATION_WORDS = {iso: re.compile(r"\b(?:" + "|".join(re.escape(w) for w in words) + r")\b") for iso, words in NATIONS.items()}
MAP_FILE = HERE / "sources/map/nations.json"
WITH_THE = {"US", "GB", "PH", "NL", "AE", "MV", "DO", "CZ", "CF", "CD"}
CHANNEL = "News Savy"
CANDIDATES = 36                # ranked by the model; the best MAX_STORIES go on air
DEEP_WORDS, BRIEF_WORDS = 60, 45   # per beat: the DEPTH top stories get up to three beats, the others one
SOURCE_CHARS = 4500            # article text handed to the writer
THIN_CHARS = 400               # scraper's text_chars below this: headline-only item, used only to reach MIN_STORIES
MIN_STORIES = 8
WORDS_PER_SEC = 2.6            # measured: edge-tts Andrew Multilingual, news tone
CLIP_SHARE, PHOTO_SHARE = 0.35, 0.55   # footage; outlet photos + footage: share of airtime, below verify_dossier's limits
ASCII_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
SINGLE_SOURCE_LEAD = "According to early reports,"
EDITIONS = {"am": ("morning", "later today"), "pm": ("evening", "tomorrow"), "": ("", "tomorrow")}   # dossier suffix -> (edition, next bulletin)
KICKERS = ("What happened", "Why it matters", "Who says what")      # on-screen label per beat of a top story
COUNT = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen".split()
# the writer talking about its own input instead of the news (2026-12-29: "The related headlines provide no additional details")
META = re.compile(r"\b(?-i:SOURCE)\b|related headlines?|source (?:text|material|article)|no (?:additional|further) (?:details|information) (?:is|are|were|was)? ?(?:provided|given|available)|(?:not|isn't) (?:provided|specified|mentioned) in|the outlets listed", re.I)
# words that take a side; allowed only inside a quotation
LOADED = re.compile(r"\b(?:regime|thugs?|heroic|brutal(?:ly)?|evil|shameful|disgraceful|so-called|slam(?:s|med)|blast(?:s|ed) (?:the|his|her|its|their)|shocking(?:ly)?|horrific|outrageous|cowardly|savage|bloodthirsty|puppet)\b", re.I)

def edition(name):
    match = re.search(r"\d{4}-\d{2}-\d{2}-(am|pm)\b", name or "")
    return EDITIONS[match.group(1) if match else ""]


def nation_name(iso):
    return ("the " if iso in WITH_THE else "") + NATIONS[iso][0]


def nations_in(headline, text):
    """Nations the story is about, most named first: a headline mention counts five times, the opening of the text once each."""
    score = {iso: 5 * len(rx.findall(headline)) + min(6, len(rx.findall(text[:1800]))) for iso, rx in NATION_WORDS.items()}
    return [iso for iso in sorted(score, key=score.get, reverse=True) if score[iso] >= 2][:5]


def place_in(text, nations, towns):
    """First town of these nations named in the text -> [name, lon, lat], for the marker on the map."""
    found = []
    for iso in nations:
        for name, lon, lat in towns[iso]["towns"]:
            at = re.search(rf"\b{re.escape(name)}\b", text)
            if at:
                found.append((at.start(), [name, lon, lat]))
    return min(found)[1] if found else None


def outro(next_time):
    return (f"That is the world right now, ranked. {CHANNEL} is free to watch, and every source is linked in the description, so you can check us. "
            f"If we got something wrong, tell us in the comments. This bulletin is read by an artificial intelligence (AI) voice. See you {next_time}.")


# ---------- plan (CPU, deterministic) ----------

def source_text(dossier, story):
    if story.get("text_file"):
        path = dossier / story["text_file"]
        if path.is_file():
            body = path.read_text(encoding="utf-8").split("\n\n", 1)[-1]   # file = headline, url, blank line, text
            return " ".join(body.split())[:SOURCE_CHARS]
    return story.get("summary") or story["headline"]


def clip_credit(clip):
    """Who posted the footage, for the on-screen credit."""
    account = re.search(r"(tiktok|twitter|x|instagram|facebook)\.com/@?([\w.]+)/(?:video|videos|status)/", clip["source_url"])
    names = {"tiktok": "TikTok", "twitter": "X", "x": "X", "instagram": "Instagram", "facebook": "Facebook"}
    return f"@{account.group(2)} on {names[account.group(1)]}" if account else clip.get("outlet", "")


def audio_cue(story):
    return "bed_urgent" if story["official_tier1"] or story["outlet_count"] >= 3 else "bed_neutral"


def build_tasks(data):
    """-> one writing task per candidate story, best news_value first; stories without article text only fill up to MIN_STORIES."""
    pairs = sorted(((b, s) for b in data["buckets"] for s in b["stories"]),
                   key=lambda p: (p[1].get("text_chars", 0) < THIN_CHARS, -p[1].get("news_value", 0)))
    rich = sum(p[1].get("text_chars", 0) >= THIN_CHARS for p in pairs)
    tasks = []
    for bucket, story in pairs[:min(CANDIDATES, max(rich, MIN_STORIES))]:
        clips = [c for c in bucket["broll_clips"] if c["matched_story_id"] == story["story_id"]][:2]
        shown = [("BROLL_CLIP", c["clip_id"]) for c in clips] + [("IMAGE_PAN", i) for i in story.get("img_ids", [])[:1]]
        if story["official_tier1"] and story.get("doc_ids"):
            shown.append(("DOCUMENT_HIGHLIGHT", story["doc_ids"][0]))
        tasks.append({"story_id": story["story_id"], "segment": bucket["segment"], "scope": bucket["scope"], "lang": story["lang"],
                      "headline": story["headline"], "outlets": story["corroborating_outlets"] or [story["outlet"]],
                      "published_npt": story["published_npt"], "url": story["url"], "official": story["official_tier1"],
                      "single_source": story["single_source_tier3"], "news_value": story.get("news_value", 0),
                      "nations": nations_in(story["headline"], f"{story.get('summary') or ''} {story.get('text_excerpt') or ''}"),
                      "visuals": shown[:1] + shown[2:] + shown[1:2] or [("DATA_CARD", None)],      # footage, then the photo, then more footage
                      "credits": {c["clip_id"]: clip_credit(c) for c in clips}, "cue": audio_cue(story),
                      "related": [r["title"] for r in story.get("related", [])][:5]})
    return tasks


def choose(tasks, ranking):
    """The model's ranking -> the stories on air, most important first: impact (0-10), then how many outlets carry it. Two
    reports of one event are told once, and no nation gets more than MAX_PER_NATION stories."""
    rows = {r.get("id"): r for r in ranking}
    score = lambda t: rows.get(t["story_id"], {}).get("impact", 0) + min(len(t["outlets"]), 6) / 4 + t["news_value"] / 100
    by_id, on_air = {t["story_id"]: t for t in tasks}, []
    for t in sorted(tasks, key=score, reverse=True):
        twin = rows.get(t["story_id"], {}).get("same_as")
        nation = (t["nations"] or [None])[0]
        if twin in by_id and twin != t["story_id"] and any(o["story_id"] == twin for o in on_air):
            continue
        if any(rows.get(o["story_id"], {}).get("same_as") == t["story_id"] for o in on_air):
            continue
        if nation and sum((o["nations"] or [None])[0] == nation for o in on_air) >= MAX_PER_NATION:
            continue
        on_air.append(t)
        if len(on_air) == MAX_STORIES:
            break
    return on_air


def budget(tasks):
    """The top DEPTH stories get up to three beats, the others one; never more words than the source can carry."""
    for n, t in enumerate(tasks):
        size = len(t["source"].split())
        t["beats"] = 1 if n >= DEPTH or size < 100 else 2 if size < 250 else 3
        t["words_per_beat"] = max(15, min(DEEP_WORDS if n < DEPTH else BRIEF_WORDS, size // t["beats"]))


def render_pdf_pages(dossier, tasks):
    """First page of each referenced PDF -> production/pages/<doc_id>.png (derived; the renderer needs no poppler)."""
    import pymupdf
    rows = json.loads((dossier / "documents/manifest.json").read_text(encoding="utf-8")).get("documents", [])
    files = {r["doc_id"]: dossier / "documents" / r["filename"] for r in rows}
    out = dossier / "production/pages"
    for doc_id in {ref for t in tasks for kind, ref in t["visuals"] if kind == "DOCUMENT_HIGHLIGHT"}:
        pdf = files.get(doc_id)
        if pdf and pdf.suffix.lower() == ".pdf" and pdf.is_file():
            out.mkdir(parents=True, exist_ok=True)
            with pymupdf.open(pdf) as document:
                document[0].get_pixmap(dpi=130).save(out / f"{doc_id}.png")


def plan(dossier):
    data = json.loads((dossier / "facts/breaking_24h_segmented.json").read_text(encoding="utf-8"))
    tasks = build_tasks(data)
    stories = {s["story_id"]: s for b in data["buckets"] for s in b["stories"]}
    for task in tasks:
        task["source"] = source_text(dossier, stories[task["story_id"]])
    render_pdf_pages(dossier, tasks)
    social = {f"{b['segment']}/{b['scope']}": b["social_posts"] for b in data["buckets"] if b["social_posts"]}
    day = re.search(r"\d{4}-\d{2}-\d{2}", dossier.name)   # the broadcast morning (run_daily_news.sh), not the scrape time
    out = {"edition_id": dossier.name, "generated_at_npt": data["generated_at_npt"], "broadcast_date": day.group(0) if day else data["generated_at_npt"][:10],
           "window": data["window"], "tasks": tasks, "social": social}
    (dossier / "production").mkdir(parents=True, exist_ok=True)
    (dossier / "production/plan.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Plan: {len(tasks)} candidate stories")
    return out


# ---------- write (GPU, open LLM) ----------

RANKING = """You are the duty editor of a world news channel whose viewers live in every country. Rank today's stories by how much they matter to the world, not to any one nation.

impact, 0 to 10: how many people it affects, how serious and lasting the consequences are, and how far they reach beyond one country.
9-10: war or peace between states, a disaster or epidemic hitting millions, a shock to the world economy.
6-8: serious consequences for a whole country or several.
3-5: important in one country only.
0-2: celebrity, sport, crime with no wider meaning, opinion, travel, adverts.
Judge every country by the same scale. A death toll in a poor country counts the same as in a rich one.
same_as: if two entries report the same event, give the id of the better one on the weaker one; otherwise an empty string.

Return JSON: {"ranking": [{"id": "...", "impact": 0, "same_as": ""}, ...]} with every id once."""
RANKING_JSON = {"type": "object", "required": ["ranking"], "properties": {"ranking": {"type": "array", "items": {
    "type": "object", "required": ["id", "impact", "same_as"],
    "properties": {"id": {"type": "string"}, "impact": {"type": "integer"}, "same_as": {"type": "string"}}}}}}

SYSTEM = """You write for News Savy, a world news channel with no home country. An experienced male presenter reads your words aloud to viewers in every part of the world.

Hard rules:
1. Use ONLY facts stated in SOURCE (and HEADLINE / RELATED). Never add names, numbers, dates, quotes, causes, reactions or consequences that are not there. If there is little to say, write less. Never mention SOURCE, headlines, outlets lists or missing details: say only the news.
2. No side. Attribute every claim to whoever makes it, give each side the same plain verbs ("said", "denied"), and never use judging words such as regime, brutal, heroic, shocking or slammed unless quoting someone.
3. Nobody is "we", "our" or "foreign". Say where a place is if viewers far away may not know it, only if SOURCE says so.
4. Write for the ear. Start with the news, not with who reported it. Mix short sentences with longer ones, 4 to 22 words, one idea each. Use contractions where a person would. No stock phrases ("in a significant development", "it remains to be seen", "tensions are rising").
5. Plain English only: no URLs, hashtags, emoji, markdown or lists. No abbreviations with full stops: write US, UN, Mr, Dr.
6. Write numbers as digits exactly as they appear in SOURCE (do not convert units, currencies or dates).
7. The beats never repeat each other.

Return JSON with keys (all values in English):
- headline_ne: on-screen headline, at most 55 characters, no full stop.
- source_ne: the OUTLETS names, comma separated.
- beat1: what happened, about {words} words: who, what, where, when.
- beat2: why it matters, about {words} words: who is affected and what it changes, only as SOURCE states it.
- beat3: who says what, about {words} words: each side's own position, attributed; if only one side is quoted, say who that is and what others have done.
- hook_ne: the most striking true fact of the story in 1 or 2 short sentences, at most 26 words. No question, no exaggeration.
- tease_ne: one headline sentence of at most 14 words, promising no more than the story says.
- recap_ne: the whole story in one sentence of at most 22 words.
- value_kind: one of why, compare, primary, data, context.
- value_ne: one sentence of the story's own value, from the input only: why it matters ("why"), a figure against an earlier one ("compare"), what an official document says ("primary"), the key figure ("data") or background ("context").
- nation: the code, from NATIONS, of the country where it happens; an empty string if NATIONS is empty.
- brief: 2-3 written sentences summarising the story for the bulletin notes."""

BEATS = ("beat1", "beat2", "beat3")
TEXT_KEYS = ("headline_ne", "source_ne", *BEATS, "hook_ne", "tease_ne", "recap_ne", "value_ne", "brief")
SCHEMA_JSON = {"type": "object", "required": [*TEXT_KEYS, "value_kind", "nation"],
               "properties": {**{k: {"type": "string"} for k in TEXT_KEYS}, "value_kind": {"type": "string", "enum": list(VALUE_KINDS)}, "nation": {"type": "string"}}}
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def numbers(text):
    return {n.replace(",", "") for n in NUMBER.findall(text.translate(ASCII_DIGITS))}


def unsupported_numbers(text, source):
    """Digits in the written text that never appear in the source; 0-10 are exempt (spelled-out small numbers)."""
    allowed = numbers(source)
    return sorted(n for n in numbers(text) if n not in allowed and not (n.isdigit() and int(n) <= 10))


def english_only(value):
    return bool(re.search("[A-Za-z]", value)) and not re.search("[\u0900-\u097f]|http|www", value)


def one_sentence(text):
    return SENTENCE_END.split(spoken(text))[0].rstrip(".?! ") + "."


def already_said(line, text):
    """The line adds nothing to the text: one sentence there holds 60% of its words (first 5 letters, so endings do not
    count) and the text has all its numbers. On 3 real editions every repeat was a value line, at 0.62-1.00."""
    words = lambda s: {w[:5] for w in re.findall(r"[a-z]+", s.lower()) if len(w) > 3}
    new = words(line)
    return bool(new) and numbers(line) <= numbers(text) and any(len(new & words(s)) >= 0.6 * len(new) for s in SENTENCE_END.split(text))


def core_problems(out, task):
    issues = []
    beats = BEATS[:task["beats"]]
    for key in ("headline_ne", "source_ne", *beats, "brief"):
        value = out.get(key, "")
        if not value.strip():
            issues.append(f"{key} is empty")
        elif not english_only(value):
            issues.append(f"{key} must be English only (no Devanagari, no URLs)")
    if len(out.get("headline_ne", "")) > 60:
        issues.append("headline_ne is longer than 55 characters")
    for key in beats:
        if len(out.get(key, "").split()) < 0.5 * task["words_per_beat"]:
            issues.append(f"{key} is too short; write about {task['words_per_beat']} words using more facts from SOURCE")
    source = " ".join([task["source"], task["headline"], *task["related"]])
    bad = unsupported_numbers(" ".join(out.get(k, "") for k in TEXT_KEYS if k != "source_ne"), source)
    notes = sorted({m.group() for k in TEXT_KEYS if k != "source_ne" for m in META.finditer(out.get(k, ""))})
    if notes:
        issues.append(f"never talk about your input, only tell the news; remove: {', '.join(notes)}")
    if bad:
        issues.append(f"these numbers are not in SOURCE, remove them: {', '.join(bad)}")
    return issues


def extra_problems(out, task):
    """The running-order fields; salvage() falls back for these instead of dropping the story."""
    issues = []
    tease, recap, hook = out.get("tease_ne", ""), out.get("recap_ne", ""), out.get("hook_ne", "")
    if not hook.strip() or not english_only(hook) or "?" in hook or len(hook.split()) > 30 or len(SENTENCE_END.split(hook.strip())) > 2:
        issues.append("hook_ne must be 1 or 2 English sentences, at most 26 words together, and not a question")
    loaded = sorted({m.group().lower() for k in TEXT_KEYS if k != "source_ne" for m in LOADED.finditer(re.sub(r'"[^"]*"|“[^”]*”', "", out.get(k, "")))})
    if loaded:
        issues.append(f"these words take a side, use neutral ones: {', '.join(loaded)}")
    if not tease.strip() or not english_only(tease) or len(tease.split()) > 16 or len(SENTENCE_END.split(tease.strip())) > 1:
        issues.append("tease_ne must be one English sentence of at most 14 words")
    if not recap.strip() or not english_only(recap) or len(recap.split()) > 26:
        issues.append("recap_ne must be one English sentence of at most 22 words")
    if task["nations"] and out.get("nation") not in task["nations"]:
        issues.append(f"nation must be one of {', '.join(task['nations'])}")
    if out.get("value_kind") not in VALUE_KINDS or not out.get("value_ne", "").strip() or not english_only(out.get("value_ne", "")):
        issues.append(f"value_kind must be one of {', '.join(VALUE_KINDS)} and value_ne one English sentence")
    return issues


def problems(out, task):
    if wrong := [k for k in {*TEXT_KEYS, *BEATS, "brief"} if not isinstance(out.get(k, ""), str)]:
        return [f"{', '.join(sorted(wrong))} must be text"]
    return core_problems(out, task) + extra_problems(out, task)


def drop_unsupported(text, source):
    """Last resort after retries: remove any sentence carrying a number absent from the source, or a note about the input."""
    kept = [s for s in SENTENCE_END.split(text) if s.strip() and not unsupported_numbers(s, source) and not META.search(s)]
    return " ".join(kept)


def user_prompt(task):
    flags = []
    if task["single_source"]:
        flags.append(f'Only one unverified outlet reports this: beat1 must begin with "{SINGLE_SOURCE_LEAD}".')
    if task["official"]:
        flags.append("An official source (ministry / central bank) is involved: attribute facts to it.")
    if task["beats"] < 3:
        flags.append(f"This is a short item: write only {' and '.join(BEATS[:task['beats']])}, and set {' and '.join(BEATS[task['beats']:])} to an empty string.")
    related = "\n".join(f"- {r}" for r in task["related"]) or "-"
    return (f"NATIONS: {', '.join(f'{i} = {NATIONS[i][0]}' for i in task['nations'])}\nOUTLETS: {', '.join(task['outlets'])}\nPUBLISHED (NPT): {task['published_npt']}\nHEADLINE: {task['headline']}\n"
            f"RELATED HEADLINES:\n{related}\n{' '.join(flags)}\n\nSOURCE:\n{task['source']}")


def write_story(llm, task, attempts=3):
    messages = [{"role": "system", "content": SYSTEM.format(words=task["words_per_beat"])},
                {"role": "user", "content": user_prompt(task)}]
    out, issues = {}, ["no answer"]
    for _ in range(attempts):
        reply = llm.create_chat_completion(messages=messages, response_format={"type": "json_object", "schema": SCHEMA_JSON},
                                           temperature=0.35, top_p=0.9, repeat_penalty=1.05, max_tokens=2400)
        content = reply["choices"][0]["message"]["content"]
        try:
            out = json.loads(content)
        except json.JSONDecodeError:
            issues = ["answer was not valid JSON"]
            continue
        issues = problems(out, task)
        if not issues:
            return out, []
        messages += [{"role": "assistant", "content": content},
                     {"role": "user", "content": "Fix these problems and return the full JSON again:\n- " + "\n- ".join(issues)}]
    return salvage(out, task, issues)


def salvage(out, task, issues):
    """After the retries: fix what code can fix safely; anything else (non-English text, empty fields) is fatal."""
    source = " ".join([task["source"], task["headline"], *task["related"]])
    for key in (*BEATS, "hook_ne", "tease_ne", "recap_ne", "value_ne", "brief"):
        out[key] = drop_unsupported(out.get(key, ""), source)
    if not out.get("source_ne") or not english_only(out["source_ne"]):
        out["source_ne"] = ", ".join(task["outlets"])
    headline = out.get("headline_ne", "")
    if len(headline) > 60:
        out["headline_ne"] = headline[:56].rsplit(" ", 1)[0]
    out.update({k: "" for k in BEATS[task["beats"]:]})
    extra = extra_problems(out, task)
    if any(i.startswith("tease_ne") for i in extra):
        out["tease_ne"] = " ".join(out.get("headline_ne", "").split()[:16])
    if any(i.startswith("recap_ne") for i in extra):
        out["recap_ne"] = SENTENCE_END.split(out.get("beat1", ""))[0]
    if any(i.startswith("hook_ne") for i in extra):
        out["hook_ne"] = one_sentence(out.get("recap_ne") or out["tease_ne"])
    if any(i.startswith("value_kind") for i in extra):
        out["value_kind"], out["value_ne"] = "", ""   # no value line rather than an invented one
    if any(i.startswith("nation") for i in extra):
        out["nation"] = (task["nations"] or [""])[0]
    remaining = [i for i in core_problems(out, task) if not i.startswith("source_ne") and "too short" not in i]
    return out, issues + [f"FATAL: {i}" for i in remaining]


def spoken(text):
    """One line, without the full stops of abbreviations: they would read (and cut the picture) as sentence ends."""
    text = re.sub(r"\b(Mr|Mrs|Ms|Dr|Prof|Gen|Col|Lt|Sgt|Rep|Sen|Gov|St|Jr|Sr|vs|No)\.(?=\s)", r"\1", text)
    text = re.sub(r"\b(?:[A-Z]\.){2,}", lambda m: m.group().replace(".", ""), text)          # U.S. -> US
    text = re.sub(r"\b([ap])\.m\.", r"\1m", text)
    return " ".join(re.sub(r"(?<=\s)([A-Z])\.(?=\s[A-Z])", r"\1", text).split())             # John F. Kennedy


def words_sec(text):
    return max(3.0, round(len(text.split()) / WORDS_PER_SEC * 2) / 2)


def long_date(iso):
    day = datetime.fromisoformat(iso)
    return f"{day:%A}, {day.day} {day:%B %Y}"


def compose(plan_data, written):
    """DESK.md running order: cold open (hook + two teases), channel ident, the stories from number one down (the top DEPTH
    in depth, then a fast round), recap, close. Over SECONDS, the lowest-ranked story goes first."""
    tasks = [t for t in plan_data["tasks"] if t["story_id"] in written][:MAX_STORIES]
    while True:
        board, parts = running_order(plan_data, written, tasks)
        if sum(r["estimated_duration_sec"] for r in board) <= SECONDS[1] - 20 or len(tasks) <= DEPTH:
            break
        tasks = tasks[:-1]
    cap_photos(board, parts)
    return [{"beat_id": f"BEAT_{n:02d}", **row} for n, row in enumerate(board, 1)]


def running_order(plan_data, written, tasks):
    towns = json.loads(MAP_FILE.read_text(encoding="utf-8"))
    board, parts = [], []

    def add(part, segment, scope, sid, text, visual, title, source, cue, **extra):
        text = spoken(text)
        board.append({"segment": segment, "scope": scope, "story_id": sid, "narration_text_ne": text,
                      "estimated_duration_sec": words_sec(text), "visual_type": visual[0], "asset_ref": visual[1],
                      "lower_third_title_ne": spoken(title)[:60], "lower_third_source_ne": spoken(source), "audio_cue": cue,
                      **{k: v for k, v in extra.items() if v}})
        parts.append(part)

    def story(t, rank):
        w, sid = written[t["story_id"]], t["story_id"]
        rows = [(i, w[k]) for i, k in enumerate(BEATS) if w.get(k, "").strip()]
        # a story with victims shows no photo or footage, unless an editor looked at every picture and said so
        hidden = VICTIMS.search(" ".join([w["headline_ne"], *(text for _, text in rows)])) and not w.get("visual_checked")
        line = one_sentence(w["value_ne"]) if w.get("value_kind") and w.get("value_ne") else ""
        told = next((n for n, (_, text) in enumerate(rows) if already_said(line, text)), None)   # the beat that already says it
        for n, (i, text) in enumerate(rows):
            value = line and n == (len(rows) - 1 if told is None else told)
            visual = ("DATA_CARD", None) if hidden else tuple(t["visuals"][min(n, len(t["visuals"]) - 1)])
            lead_in = f"Number {COUNT[rank]}. " if n == 0 and rank <= DEPTH else ""
            add(f"story{n + 1}", t["segment"], t["scope"], sid, f"{lead_in}{text} {line if value and told is None else ''}",
                visual, w["headline_ne"], f"Source: {w['source_ne']}", t["cue"], role="lead" if rank == 1 else None, rank=rank,
                kicker=KICKERS[i] if len(rows) > 1 else None, asset_credit=t.get("credits", {}).get(visual[1]), value_kind=w["value_kind"] if value else None,
                nation=w.get("nation"), place=place_in(text, [w["nation"]], towns) if w.get("nation") else None, visual_checked=w.get("visual_checked"), map=w.get("map"))

    split = lambda text: [s for s in SENTENCE_END.split(spoken(text)) if s.strip()]
    ids = [t["story_id"] for t in tasks]
    hook = split(written[ids[0]]["hook_ne"])
    teases = [one_sentence(written[i]["tease_ne"]) for i in ids[1:3]]
    # headline_ids: the story whose picture runs under each sentence
    add("hook", "open", None, None, " ".join([*hook, *teases]), ("SEGMENT_BUMPER", None), CHANNEL, "", "bed_urgent",
        role="hook", headline_ids=[ids[0]] * len(hook) + ids[1:3])
    name, next_time = edition(plan_data.get("edition_id"))
    date = long_date(plan_data.get("broadcast_date", plan_data["generated_at_npt"]))
    add("ident", "open", None, None, f"This is {CHANNEL}. {COUNT[len(tasks)].capitalize()} stories from around the world, ranked by how much they matter. "
        f"It's {f'the {name} of ' if name else ''}{date}.", ("SEGMENT_BUMPER", None), CHANNEL, "", "intro_sting")
    for rank, t in enumerate(tasks, 1):
        if rank == DEPTH + 1:
            add("round", tasks[0]["segment"], None, None, "Now, the rest of the world, fast.", ("SEGMENT_BUMPER", None), "Around the world", "", "segment_sting")
        story(t, rank)
    add("recap", "close", None, None, "If you remember three things today. " + " ".join(one_sentence(written[i]["recap_ne"]) for i in ids[:3]),
        ("SEGMENT_BUMPER", None), "Three things to remember", "", "segment_sting", role="recap", headline_ids=[None, *ids[:3]])
    add("outro", "close", None, None, outro(next_time), ("SEGMENT_BUMPER", None), CHANNEL, "", "outro_sting")
    return board, parts


def cap_photos(board, parts):
    """Outlet pictures under PHOTO_SHARE of the airtime: later beats give theirs up first, lower-ranked stories before the lead."""
    total = sum(r["estimated_duration_sec"] for r in board)
    shown = lambda kinds: sum(r["estimated_duration_sec"] for r in board if r["visual_type"] in kinds)
    for part, kinds, limit in [(f"story{n}", kinds, limit) for kinds, limit in ((("BROLL_CLIP",), CLIP_SHARE), (("IMAGE_PAN", "BROLL_CLIP"), PHOTO_SHARE)) for n in (3, 2, 1)]:
        for row, p in reversed(list(zip(board, parts))):
            if shown(kinds) <= limit * total:
                break
            if p == part and row["visual_type"] == kinds[0]:
                row["visual_type"], row["asset_ref"] = "DATA_CARD", None


def brief_md(plan_data, written):
    lines = [f"# News brief — {long_date(plan_data.get('broadcast_date', plan_data['generated_at_npt']))}", "", "Ranked by impact on the world.", ""]
    for rank, t in enumerate((t for t in plan_data["tasks"] if t["story_id"] in written), 1):
        w = written[t["story_id"]]
        flag = " [developing - unverified]" if t["single_source"] else ""
        lines += [f"## {rank}. {w['headline_ne']}{flag}", "", spoken(w["brief"]), "", f"Source: {w['source_ne']} | Published: {t['published_npt']} | {t['url']}", ""]
    for posts in plan_data["social"].values():
        lines += [f"> On social media ({post['outlet']}): {post['text'][:200]}\n" for post in posts[:2]]
    return "\n".join(lines)


def rank_stories(llm, tasks):
    """One call that sees every candidate side by side; without a usable answer the scraper's news_value decides."""
    listing = "\n\n".join(f"id: {t['story_id']}\nheadline: {t['headline']}\noutlets: {len(t['outlets'])}\ntext: {' '.join(t['source'].split()[:60])}" for t in tasks)
    for _ in range(2):
        reply = llm.create_chat_completion(messages=[{"role": "system", "content": RANKING}, {"role": "user", "content": listing}],
                                           response_format={"type": "json_object", "schema": RANKING_JSON}, temperature=0.1, max_tokens=1600)
        try:
            ranking = json.loads(reply["choices"][0]["message"]["content"])["ranking"]
        except (json.JSONDecodeError, KeyError, TypeError):
            continue
        known = {r["id"] for r in ranking} & {t["story_id"] for t in tasks}
        if len(known) >= 0.8 * len(tasks):
            return ranking
    print("WARNING: no usable ranking from the model; using the scraper's news_value", flush=True)
    return []


def write(dossier, model_path, limit=None):
    from llama_cpp import Llama
    plan_data = json.loads((dossier / "production/plan.json").read_text(encoding="utf-8"))
    llm = Llama(model_path=str(model_path), n_gpu_layers=-1, n_ctx=8192, flash_attn=True, n_threads=os.cpu_count(), verbose=False)   # CPU runners: all cores, not half
    written, gaps = {}, []
    plan_data["tasks"] = choose(plan_data["tasks"], rank_stories(llm, plan_data["tasks"]))
    budget(plan_data["tasks"])
    for i, task in enumerate(plan_data["tasks"][:limit], 1):
        started = datetime.now()
        out, issues = write_story(llm, task)
        if any(i.startswith("FATAL") for i in issues) or len(out.get("beat1", "").split()) < min(12, task["words_per_beat"]):
            gaps.append(f"{task['story_id']}: dropped ({'; '.join(issues)})")
            continue
        if issues:
            gaps.append(f"{task['story_id']}: kept after cleanup ({'; '.join(issues)})")
        written[task["story_id"]] = out
        print(f"  [{i}/{len(plan_data['tasks'])}] {task['story_id']} {out['headline_ne']} ({(datetime.now() - started).seconds}s)", flush=True)
    return finish(dossier, plan_data, written, gaps)


def unnamed(sid, w, facts):
    """Outlets on screen whose article belongs to another story that `also` does not name: nobody could check their facts."""
    first = lambda name: name.removeprefix("The ").split()[0].lower()
    lost = [i for i in w.get("also", []) if i not in facts or i == sid]
    if lost:
        return [f"also: {', '.join(lost)} is not another story of the dossier"]
    own = {first(o) for o in [facts[sid]["outlet"], *facts[sid].get("corroborating_outlets", []), *(facts[i]["outlet"] for i in w.get("also", []))]}
    others = {first(s["outlet"]) for s in facts.values()} - own
    return [f"source_ne names {o.strip()}: put the story_id of its article into also, or leave out the outlet and its facts" for o in w["source_ne"].split(",") if o.strip() and first(o.strip()) in others]


def build(dossier):
    """production/written.json (an editor's script) -> the same checks and files as write()."""
    plan_data, script = (json.loads((dossier / "production" / name).read_text(encoding="utf-8")) for name in ("plan.json", "written.json"))
    tasks = {t["story_id"]: t for t in plan_data["tasks"]}
    plan_data["tasks"] = [{**tasks[sid], **script.get("tasks", {}).get(sid, {})} for sid in script["order"]]
    found = dossier / "facts/breaking_24h_segmented.json"
    facts = {s["story_id"]: s for b in json.loads(found.read_text(encoding="utf-8"))["buckets"] for s in b["stories"]} if found.is_file() else {}
    faults = []
    for t in plan_data["tasks"]:
        w = script["stories"][t["story_id"]]
        t.update(beats=sum(bool(w.get(k, "").strip()) for k in BEATS), words_per_beat=15)
        faults += [f"{t['story_id']}: {issue}" for issue in problems(w, t) + (unnamed(t["story_id"], w, facts) if t["story_id"] in facts else [])]
    if faults:
        raise SystemExit("written.json needs fixing:\n- " + "\n- ".join(faults))
    return finish(dossier, plan_data, script["stories"], [])


def finish(dossier, plan_data, written, gaps):
    """Written stories -> storyboard, narration, brief and gap list on disk."""
    if not written:
        raise SystemExit("writer produced no usable story")
    board = compose(plan_data, written)
    on_air = {b["story_id"] for b in board}
    gaps += [f"{sid}: cut to keep the bulletin under {SECONDS[1]} s" for sid in written if sid not in on_air]
    written = {sid: w for sid, w in written.items() if sid in on_air}   # a dropped story stays out of the brief too
    production = dossier / "production"
    (production / "storyboard.json").write_text(json.dumps(board, ensure_ascii=False, indent=1), encoding="utf-8")
    (production / "narration_script_ne.txt").write_text("".join(f"[{b['beat_id']}]\n{b['narration_text_ne']}\n" for b in board), encoding="utf-8")
    (dossier / "DAILY_BRIEF_NE.md").write_text(brief_md(plan_data, written), encoding="utf-8")
    (production / "desk_gaps.txt").write_text("\n".join(gaps) + "\n", encoding="utf-8")
    total = sum(b["estimated_duration_sec"] for b in board)
    print(f"Desk: {len(written)}/{len(plan_data['tasks'])} stories, {len(board)} beats, ~{total / 60:.1f} min; {len(gaps)} gap(s)")
    return board


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan").add_argument("dossier_dir", type=Path)
    sub.add_parser("build").add_argument("dossier_dir", type=Path)
    w = sub.add_parser("write")
    w.add_argument("dossier_dir", type=Path)
    w.add_argument("--model", type=Path, required=True, help="GGUF model file")
    w.add_argument("--limit", type=int, help="write only the first N stories (testing)")
    args = parser.parse_args()
    dossier = args.dossier_dir.resolve()
    if args.command == "plan":
        plan(dossier)
    elif args.command == "build":
        build(dossier)
    else:
        write(dossier, args.model, args.limit)
    return 0


if __name__ == "__main__":
    sys.exit(main())
