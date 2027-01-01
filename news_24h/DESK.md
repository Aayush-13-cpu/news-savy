---
name: news-24h-desk
description: Turn a daily dossier's facts/breaking_24h_segmented.json into the News Savy world bulletin - stories ranked by impact, the spoken script and the storyboard contract. Use for the daily bulletin (news_24h/dossiers/daily-YYYY-MM-DD).
---

# News Savy desk: the world, ranked

News Savy has no home country. Viewers can be anywhere, so nobody is "we", "our" or "foreign", and no nation gets more than 3 stories.

## Input (read-only)

- `<dossier>/facts/breaking_24h_segmented.json`: one bucket (`world` / `international`) with `stories[]` and `broll_clips[]`. Story fields: `story_id`, `headline`, `outlet`, `corroborating_outlets`, `single_source_tier3`, `published_npt`, `text_file` (full article), `img_ids`, `doc_ids`, `related[]`, `news_value` (coverage and freshness, only a first guess at importance).
- `production/plan.json` (`desk_open.py plan`): the candidate stories with source text, nations, pictures and credits.
- Manifests in `images/`, `documents/`, `clips/`. **Never edit them.**

## 1. Rank

Order by impact on the world: how many people a story affects, how serious and lasting the consequences are, how far they reach beyond one country. Judge every country by the same scale; how many outlets carry a story only breaks ties. No sport, celebrity, opinion or routine crime. Tell one event once. 8-14 stories.

## 2. Facts and balance

- Use only facts in the story's own sources. Never invent numbers, names, quotes, causes or consequences. Drop a story that cannot be written truthfully and log it with `audit_logger.py`.
- Facts from the article of another story in the dossier are fine when it is the same event: put that story's id into `also`. Those articles are linked in the description and given to the last editor; a fact from an article that is not named there is refused.
- People watch up to a day later: name the weekday or the date in a story, never today, tonight, tomorrow or yesterday.
- An analyst's view is said as that analyst's view, with the name. Add no conclusion of your own.
- Attribute every claim to whoever makes it. Every side gets the same plain verbs (said, denied). No judging words (regime, brutal, heroic, slammed) outside a quotation.
- Say what is not confirmed. Allegations stay allegations.
- Never talk about the input itself ("the related headlines give no details").

## 3. Write for the ear

A confident male newsreader with authority reads it: strong verbs, firm full stops, the most important word early. Start with the news, not the source. Mix short and longer sentences, 4-22 words, one idea each. Contractions are fine. No stock phrases ("it remains to be seen", "tensions are rising"). No greeting before the news.

## 4. Running order (`verify_dossier.py --mode daily_news` enforces it)

1. **Hook** (`role: hook`): 1-2 sentences with the most striking true fact of story 1, then one sentence each for stories 2 and 3. It plays over their own footage from the first frame. No question, no exaggeration.
2. **Ident**: channel name, number of stories, date.
3. **Stories 1-5 in depth**, up to three beats each: What happened / Why it matters / Who says what.
4. **"Now, the rest of the world, fast."** Stories 6 onwards, one beat each. End on a lighter true story when there is one.
5. **Recap** (`role: recap`): three things to remember.
6. **Close**: sources in the description, corrections, and the sentence with "artificial intelligence (AI) voice". Never remove it.

At least 80% of stories, always the lead, carry a value line (`value_kind`: why, compare, primary, data, context). Length 8-20 minutes; 9-12 is the aim.

## 5. Pictures

- After you finish, `shorts/pipeline/footage.py` finds clips, photos and the article of every story, looks at each one, and the renderer runs them under the whole narration. The owner chose this on 2026-12-30. Every shot is short, without its own sound, and credited on screen. Name places and people exactly: that is what finds the footage.
- What you choose here only fills in where that finds nothing. It must show the same story. In the storyboard, footage is at most 40% of airtime, footage plus outlet photos at most 60%.
- A story that reports deaths or injuries shows a map of the place, not a photo or clip. An editor who has looked at every picture of that story (no dead, injured or grieving people, nothing graphic, right event) may set `visual_checked: true`.
- `map: true` shows the satellite map instead of the story's photo: for a placeholder logo, a misleading photo, or when the place is the story.

## Output

Write `production/written.json`: `{"order": [story_id, ...], "stories": {story_id: {headline_ne, source_ne, beat1, beat2, beat3, hook_ne, tease_ne, recap_ne, value_kind, value_ne, nation, brief, also?, visual_checked?, map?}}, "tasks": {story_id: {optional overrides of plan.json, e.g. merged source, visuals, credits}}}`. Field names keep their old `_ne` suffix; all text is English. `brief` is text too: one or two written sentences for the day's summary. Stories 6 onwards leave `beat2` and `beat3` empty strings.

Then run `../.venv/bin/python scripts/desk_open.py build <dossier>`: it checks every number against the sources and writes `production/storyboard.json`, `production/narration_script_ne.txt` and `DAILY_BRIEF_NE.md`. Fix what it reports, then run `python3 ../scripts/verify_dossier.py --mode daily_news <dossier>` until it prints `PASS`.
