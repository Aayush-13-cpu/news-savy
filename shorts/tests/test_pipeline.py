import copy
import json
import subprocess

import numpy as np
import pytest
from PIL import Image

from pipeline import build, clips, footage, media, posts, write
from pipeline.audio import spoken
from pipeline.build import chunks, frame, outline, seen, when
from pipeline.audio import tidy
from pipeline.clips import cut, fetch_media, flat, from_bluesky, from_telegram, from_x
from pipeline.common import locate
from pipeline.footage import order
from pipeline.media import near
from pipeline.people import fits
from pipeline.scrape import cluster, newest
from pipeline.write import biggest, convert, numbers, problems, settle, toll

SOURCE = "Fire at Havana port. The army of Cuba says 1,750 people fled and three ships burned, Maria Lopez reported."
BEAT = {"text": "Cuba says 1,750 people have fled a fire in the port of Havana after three ships burned there.", "place": "Havana", "zoom": "city", "emphasis": ["fled"], "animation": "fire",
        "animation_word": "fire", "animation_from": "", "number": "1,750", "number_before": "", "number_after": "people fled"}
STORY = {"countries": ["Cuba"], "photos": ["Havana harbor"], "beats": [BEAT, BEAT | {"text": "The army says it is still burning.", "number": "", "animation": "none"}]}


def test_good_story_passes_and_converts():
    assert problems(STORY, SOURCE) == []
    story = convert(STORY, {"title": "Fire", "source": "BBC", "url": "https://x"})
    assert story["countries"] == ["CU"]
    assert story["beats"][0]["stat"]["value"] == 1750


def test_invented_facts_are_found():
    for old, new, words in [("1,750", "1,900", "1900"), ("Cuba says", "Cuba and Rodriguez say", "rodriguez"), ("three", "four", "number 4")]:
        bad = copy.deepcopy(STORY)
        bad["beats"][0]["text"] = BEAT["text"].replace(old, new)
        assert any(words in p for p in problems(bad, SOURCE)), new
    lost = copy.deepcopy(STORY)
    lost["beats"][0]["place"] = "Atlantis"
    assert any("Atlantis" in p for p in problems(lost, SOURCE))


def test_small_slips_are_mended():
    story = copy.deepcopy(STORY)
    story["beats"][0] |= {"place": "Port of Havana", "number_before": "1,750", "number_after": "people fled, and another man died for a"}
    story["beats"][1] |= {"text": "The army says it struck again.", "place": "Atlantis", "number": "0", "animation": "strike", "animation_from": "nowhere"}
    a, b = settle(story)["beats"]
    assert (a["place"], a["number_before"], a["number_after"]) == ("Havana", "", "people fled")
    assert (b["place"], b["number"], b["animation"]) == ("Cuba", "", "explosion")
    assert problems(story, SOURCE) == []


def test_numbers():
    assert numbers("83.7% of 14,000, and two.") == {"83.7", "14000", "2"}


def test_same_event_becomes_one_story():
    def item(t): return {"title": t, "summary": "", "age": 1, "source": t[:3]}
    groups = cluster([item("Cuba port hit by US strike"), item("US strike hits port in Cuba"), item("Serbia elects professor president"), item("Ebola cases rise in Congo")])
    assert sorted(map(len, groups)) == [1, 1, 2]


def test_captions_follow_the_voice():
    words = [{"w": w, "t": i * 0.3, "em": False} for i, w in enumerate("Iran says four oil tankers have hit mines, and more.".split())]
    got = chunks(words, 3.2)
    assert [w["w"] for c in got for w in c["words"]] == "Iran says four oil tankers have hit mines and more".split()
    assert all(len(c["words"]) <= 4 and a["end"] <= b["start"] for a, b in zip(got, got[1:]) for c in (a, b))
    assert when("tankers", words, 9) == 4 * 0.3 and when("zebra", words, 9) == 9


def test_spoken():
    assert spoken("$1.5 billion or 83.7%") == "1.5 billion dollars or 83.7 percent"


TELEGRAM = """<div class="tgme_widget_message js" data-post="gov/1"><div class="tgme_widget_message_text">Fire in Havana</div><video src="https://cdn4.telesco.pe/a.mp4"></video>
<a class="tgme_widget_message_date"><time datetime="2026-12-28T08:00:00+00:00"></time></a></div>
<div class="tgme_widget_message js" data-post="gov/2"><a class="tgme_widget_message_forwarded_from">x</a><a class="tgme_widget_message_date"><time datetime="2026-12-28T08:00:00+00:00"></time></a></div>"""


def test_telegram_posts_without_forwards():
    (post,) = from_telegram(TELEGRAM)
    assert post["url"] == "https://t.me/gov/1" and post["media"] == [{"kind": "video", "url": "https://cdn4.telesco.pe/a.mp4"}]


def test_x_posts_take_the_medium_file_and_skip_reposts():
    def tweet(text): return {"content": {"tweet": {"id_str": "5", "full_text": text, "created_at": "Mon Dec 28 08:00:00 +0000 2026", "user": {"screen_name": "gov"}, "extended_entities": {"media": [
        {"type": "video", "video_info": {"variants": [{"content_type": "video/mp4", "bitrate": b, "url": f"https://video.twimg.com/{b}.mp4"} for b in (256000, 2176000, 10368000)]}}]}}}}
    page = '<script id="__NEXT_DATA__" type="application/json">' + json.dumps({"props": {"pageProps": {"timeline": {"entries": [tweet("Fire"), tweet("RT @a: Fire")]}}}}) + "</script>"
    (post,) = from_x(page)
    assert post["media"][0]["url"].endswith("/2176000.mp4")


def test_media_only_from_the_two_networks(tmp_path):
    for url in ("https://169.254.169.254/x", "http://video.twimg.com/x", "https://video.twimg.com.evil.org/x"):
        with pytest.raises(ValueError):
            fetch_media(url, tmp_path / "x")


def test_words_with_one_start_are_spread_and_silence_is_cut():
    voice = np.concatenate([np.zeros(2400), np.full(24000, 0.5), np.zeros(9600)]).astype(np.float32)
    samples, starts = tidy(voice, [0.1, 0.5, 0.5, 0.9])
    assert len(samples) / 24000 == pytest.approx(1.11, abs=0.02)
    assert starts == pytest.approx([0.0, 0.33, 0.53, 0.73], abs=0.02)


def test_bluesky_posts_without_reposts():
    post = {"uri": "at://x/app.bsky.feed.post/1", "author": {"handle": "who.int"}, "indexedAt": "2026-12-28T08:00:00.000Z", "record": {"text": "Ebola"}, "embed": {"playlist": "https://video.bsky.app/a/playlist.m3u8"}}
    (found,) = from_bluesky(json.dumps({"feed": [{"post": post}, {"post": post, "reason": {}}]}))
    assert found["media"] == [{"kind": "video", "url": "https://video.bsky.app/a/playlist.m3u8"}]


def test_photo_is_from_the_right_washington():
    def at(lat, lon): return {"GPSLatitude": {"value": lat}, "GPSLongitude": {"value": lon}}
    dc = locate("Washington", ["US"])
    assert near(at(38.9, -77.0), dc) and near({}, dc) and not near(at(37.1, -113.5), dc)


def meta(lic): return {"LicenseShortName": {"value": lic}, "DateTimeOriginal": {"value": "2013"}, "Artist": {"value": "A"}}

def page(i, name, lic): return {"index": i, "title": f"File:{name}.jpg", "imageinfo": [{"width": 1600, "height": 900, "thumburl": name, "descriptionurl": name, "extmetadata": meta(lic)}]}


def test_states_and_gaza_are_where_they_are():
    florida, gaza = locate("Florida", ["CU", "US"]), locate("Gaza", ["PS", "IL"])
    assert florida["iso"] == "US" and abs(florida["lat"] - 28) < 2 and abs(florida["lon"] + 82) < 2
    assert gaza["iso"] == "PS" and gaza["country"] and abs(gaza["lat"] - 31.4) < 0.2 and abs(gaza["lon"] - 34.4) < 0.2
    assert locate("New York", ["US"])["lat"] < 41 and locate("Gaza City", ["PS"])["lon"] < 34.6 and locate("Georgia")["iso"] == "GE"


def test_names_of_neighbours_do_not_stand_on_each_other():
    assert build.covered("UA", "BY", build.frame(["UA", "BY"])) and not build.covered("BY", "UA", build.frame(["BY", "UA"]))


def test_busy_photo_search_falls_back_to_the_article(monkeypatch):
    class Busy:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"error": {"code": "too-busy"}}
    monkeypatch.setattr(media, "busy", 5)
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    monkeypatch.setattr(media.http, "get", lambda *a, **k: Busy())
    monkeypatch.setattr(media, "article_pictures", lambda title: [page(0, "Boulevard in Kinshasa", "CC BY 2.0"), page(1, "Kinshasa street", "CC BY-SA 4.0"), page(2, "Kinshasa map view", "CC0")])
    assert [p["image"] for p in media.search("Kinshasa", ("CD",))] == ["Boulevard in Kinshasa"]
    with pytest.raises(media.requests.RequestException):
        media.search("Ebola treatment", ("CD",))


def test_only_two_clips_that_look_right_are_used(monkeypatch):
    def post(i, text): return {"url": str(i), "text": text, "countries": [], "name": "a", "time": "2026-12-28T08:00", "media": [{"kind": "video"}]}
    looked, used = [], {"9"}
    monkeypatch.setattr(write, "looks_right", lambda p, told: looked.append(p["url"]) or (None if p["url"] == "0" else {"title": "Fire in Havana", "best": 1.0}))
    monkeypatch.setattr(write, "ask", lambda *a, **k: {"marks": [2, 1, 2, 2, 2]})
    monkeypatch.setattr(write, "search", lambda queries: [])
    story = {"headline": "Fire in Havana", "strap": "", "search": [], "countries": ["CU"], "beats": [{"text": "A fire burns in Havana port.", "focus": "Havana"}]}
    found = write.pick(story, [post(9, "Havana fire"), *(post(i, "Fire in Havana port") for i in range(5)), post(7, "Snow in Oslo")], used)
    assert [(p["url"], p["title"]) for p in found] == [("2", "Fire in Havana"), ("3", "Fire in Havana")] and looked == ["0", "2", "3"] and used == {"9", "2", "3"}


def test_all_clips_of_a_story_are_looked_at_in_one_question(monkeypatch):
    good = {"seen": "x", "filmed": True, "lettering": False, "talking": False, "packaged": False, "wounded": False, "cheerful": False, "related": True, "best": 2, "title": "Port"}
    posts, asked = [{"url": u, "text": u} for u in "abc"], []
    monkeypatch.setattr(write, "moments", lambda p: None if p["url"] == "b" else (p["url"], 8.0))  # b cannot be downloaded
    answers = [good | {"number": 1, "wounded": True}, good | {"number": 2}]
    monkeypatch.setattr(write, "ask", lambda *a, **k: asked.append(k["image"]) or {"videos": answers})
    assert write.look_together(posts, "A fire") == {"c": {"title": "Port", "best": 0.5, "seconds": 8.0}} and asked == [["a", "c"]]
    answers.reverse()
    with pytest.raises(ValueError):
        write.look_together(posts, "A fire")


def test_one_weak_sentence_does_not_lose_the_story(monkeypatch):
    story = {"countries": ["Cuba"], "photos": [], "search": [], "strap": "Fire kills 99 in Havana", "topic": "DISASTER", "beats": [BEAT, BEAT | {"text": "The army says the fire is still burning there.", "number": ""}, BEAT | {"text": "People of Havana have never seen this before.", "number": ""}]}
    monkeypatch.setattr(write, "ask", lambda prompt, *a, **k: {"sentences": [{"supported": i != 2, "problem": "x"} for i in range(4)]} if "Sentences from" in prompt else copy.deepcopy(story))
    done = write.write({"items": [{"source": "BBC", "title": "Fire", "url": "u", "summary": SOURCE + " It is still burning.", "text": ""}]})
    assert len(done["beats"]) == 2 and done["strap"] == ""  # 99 is invented


def test_a_country_is_told_once():
    assert write.told_already("Trump claims Cuban drones", {"CU"}) and not write.told_already("Fire in Oman and Cuba", {"CU"}) and not write.told_already("Trump signs law in US", {"US"})


@pytest.mark.parametrize("iso", ["US", "RU", "CL", "ID", "CU", "BD", "LB", "FR"])
def test_the_whole_country_is_in_the_picture(iso):
    cam = frame([iso])
    points = [seen(cam["lat"], cam["lon"], y, x) for y, x in outline([iso])]
    assert max(abs(x) for x, _ in points) < cam["span"] / 2
    assert max(y for _, y in points) - min(y for _, y in points) < cam["span"] * 0.5  # the free height above the card


def test_far_territories_do_not_move_the_camera():
    assert max(y for y, _ in outline(["US"])) > 70 and min(y for y, _ in outline(["FR"])) > 40


def test_a_portrait_is_never_of_a_namesake():
    office = {"title": "Alexander Stubb", "extract": "Alexander Stubb is the president of Finland."}
    assert fits(office, {"P39": []}, "Alexander Stubb", "Missile over Finland")
    assert not fits(office, {"P39": []}, "Alexander Stubb", "Fire in Cuba") and not fits(office, {}, "Alexander Stubb", "Finland") and not fits(office, {"P39": [], "P570": []}, "Alexander Stubb", "Finland")


def test_captions_do_not_stop_on_a_small_word():
    said = "They struck a site and a naval shipyard in Havana.".split()
    lines = [[w["w"] for w in c["words"]] for c in chunks([{"w": w, "t": i * 0.3} for i, w in enumerate(said)], 3)]
    assert sum(lines, []) == [*said[:-1], "Havana"] and not any(line[-1] in ("a", "and", "in") for line in lines)


def test_the_newest_article_of_each_newsroom_is_read():
    assert [i["age"] for i in newest([{"source": "A", "age": 9}, {"source": "B", "age": 5}, {"source": "A", "age": 1}])] == [1, 5]


def test_no_blast_on_the_map_that_nobody_reported():
    def shown(text):
        return settle({"countries": ["Cuba"], "beats": [BEAT | {"text": text, "animation": "explosion", "animation_from": ""}]})["beats"][0]["animation"]
    assert shown("The UN warns that regional conflict would devastate the coast.") == "none"
    assert shown("The US has struck a shipyard in Havana.") == "explosion"


def test_the_toll_is_the_one_in_the_headline():
    story = {"beats": [{"text": "Gunmen killed at least 18 people in a village."}]}
    assert toll(story, "Gunmen kill at least 21 in Nigeria")
    assert not toll(story, "Gunmen kill 18 in Nigeria")


def test_an_event_in_many_pieces_opens_the_video():
    groups = [{"items": [{"title": x}]} for x in ["Fire in Peru", "Cuba marches", "Trump on Cuba", "Cuba asks the UN", "Flights to Cuba stop"]]
    assert biggest(groups, [0, 3]) == [3]
    assert biggest(groups[:3], [0]) == []


def test_a_plain_logo_card_is_not_footage(tmp_path):
    Image.new("RGB", (972, 544), "green").save(tmp_path / "a.jpg")
    Image.linear_gradient("L").resize((972, 544)).save(tmp_path / "b.jpg")
    assert flat(tmp_path / "a.jpg") and not flat(tmp_path / "b.jpg")


def test_five_posts_and_pictures_of_the_event_first(tmp_path, monkeypatch):
    monkeypatch.setattr(posts, "WORK", tmp_path / "work")
    monkeypatch.setattr(posts, "ROOT", tmp_path)
    monkeypatch.setattr(posts, "open_photo", lambda url: Image.new("RGB", (1200, 675)) if "good" in url else (_ for _ in ()).throw(ValueError("gone")))
    for f in ("work/clips/0_0/still.jpg", "work/photos/0.jpg"):
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (9, 9)).save(tmp_path / f)
    clip = {"kind": "news", "src": "/work/clips/0_0", "frames": 90, "credit": "@A / X", "by": "@a on X"}
    file = {"kind": "news", "src": "/work/photos/0.jpg", "credit": "FILE 2020", "by": "B, CC BY 4.0"}

    def day(kinds):
        story = {"headline": "Russia : a breach", "strap": "", "source": "BBC", "url": "https://bbc.com/x", "countries": ["RU"], "beats": [{"text": "Russia admits it."}]}
        photo = {"p": {"url": "https://good/1.jpg", "source": "BBC", "page": "https://bbc.com/x"}, "gone": {"url": "https://bad", "source": "BBC", "page": ""}}
        cards = {"file": [file], "none": [{"kind": "news", "src": "/work/reports/0_0.jpg", "credit": "", "by": ""}]}
        return posts.posts({"stories": [{"beats": [{"cards": cards.get(k, [file, clip])}]} for k in kinds]}, {"stories": [story | {"photo": photo.get(k)} for k in kinds]})
    assert [p["n"] for p in day(["file", "p", "clip", "file", "p", "clip", "p"])] == [1, 2, 4, 5, 6]  # five, and no file photos while there are real ones
    assert [(p["n"], p.get("report")) for p in day(["none", "p", "none", "none", "none"])] == [(0, True), (1, None), (2, True), (3, True)]  # headlines only up to the four that a package needs
    assert [p["n"] for p in day(["none", "p", "p", "p", "p"])] == [1, 2, 3, 4]
    first, second, third = day(["p", "gone", "file"])
    assert first["src"] == "/work/posts/0.jpg" and second["src"] == "/work/clips/0_0/still.jpg" and third["credit"] == "FILE 2020"  # each falls back to the next best
    assert first["title"] == "Russia: a breach" and first["file"] == "post-1.jpg" and "https://bbc.com/x" in posts.caption(first) and "#NewsSavy" in posts.caption(first)


def test_the_model_can_refuse_every_article_photo(monkeypatch):
    monkeypatch.setattr(write, "open_photo", lambda url: Image.new("RGB", (1200, 675)))
    group = {"items": [{"image": "https://a", "source": "BBC", "url": "u"}, {"source": "CNA", "url": "v"}, {"image": "https://b", "source": "DW", "url": "w"}]}
    story = {"headline": "Fire", "beats": [{"text": "A fire."}]}
    monkeypatch.setattr(write, "ask", lambda *a, **k: {"seen": "", "pick": 2})
    assert write.event_photo(group, story) == {"url": "https://b", "source": "DW", "page": "w"}
    monkeypatch.setattr(write, "ask", lambda *a, **k: {"seen": "logos", "pick": 0})
    assert write.event_photo(group, story) is None


def test_no_smiles_over_the_dead(monkeypatch):
    seen = {"filmed": True, "related": True, "lettering": False, "talking": False, "packaged": False, "wounded": False, "cheerful": True, "title": "People in Gaza", "best": 3}

    def fake(wanted, folder, n):
        (folder / "0_0").mkdir(parents=True)
        for i in (1, 2, 3):
            Image.new("RGB", (972, 544)).save(folder / "0_0" / f"{i:04d}.jpg")
        return [{"frames": 3}]
    monkeypatch.setattr(write, "clips", fake)
    monkeypatch.setattr(write, "ask", lambda *a, **k: seen)
    assert write.looks_right({"url": "u", "text": "t"}, "41 people were killed") is None
    assert write.looks_right({"url": "u", "text": "t"}, "The bridge is open again") == {"title": "People in Gaza", "best": 1.0, "seconds": 0.1}


def test_photos_show_the_building_and_nothing_graphic(monkeypatch):
    class Found:
        status_code = 200
        def raise_for_status(self): pass
        def json(self): return {"query": {"pages": [page(0, "Google TV Remotes at YouTube Headquarters", "CC BY 2.0"), page(1, "Google Headquarters in California United States", "CC BY 2.0"), page(2, "Google Headquarters ambulance", "CC BY 2.0")]}}
    monkeypatch.setattr(media.time, "sleep", lambda s: None)
    monkeypatch.setattr(media.http, "get", lambda *a, **k: Found())
    assert [p["image"] for p in media.search("Google headquarters", ("US",))] == ["Google Headquarters in California United States"]


@pytest.mark.parametrize("best", [0.0, 0.5, 1.0])
def test_every_clip_gives_a_still(tmp_path, best):  # the last moment once gave none, and with it no posts at all
    source = tmp_path / "a.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=10:duration=4", str(source)], check=True)
    assert cut(source, tmp_path / "out", False, None, best) > 90 and Image.open(tmp_path / "out/still.jpg").width == 320


def test_bulletin_shots_start_with_footage_and_mix_in_stills():
    clips, stills = [{"file": "a", "seconds": 12.0}, {"file": "b", "seconds": 6.0}], [{"file": "p"}, {"file": "map"}, {"file": "article"}]
    row = order(clips, stills)
    assert [s["file"] for s in row] == ["a", "p", "b", "a", "map", "article"]
    assert row[3]["start"] == 6.5 and order([], stills) == stills  # a long clip comes back with its second half


def test_a_clip_is_loaded_only_once(monkeypatch, tmp_path):
    loaded = []
    monkeypatch.setattr(clips, "KEEP", tmp_path)
    monkeypatch.setattr(clips, "load", lambda url, dest: loaded.append(url) or dest.write_text("film"))
    for name in "ab":
        clips.fetch_media("https://x/1", tmp_path / name)
    assert loaded == ["https://x/1"] and (tmp_path / "b").read_text() == "film"


def test_an_unreachable_site_is_asked_only_once(monkeypatch):
    asked = []

    def get(url, **k):
        asked.append(url)
        raise clips.requests.ConnectTimeout()
    monkeypatch.setattr(clips.http, "get", get)
    assert clips.posts() == [] and len(asked) == 3


def test_file_photos_that_mean_nothing_are_left_out(monkeypatch, tmp_path):
    for n in "ab":
        Image.new("RGB", (900, 500)).save(tmp_path / f"{n}.jpg")
    shots = {"s": [{"kind": "map"}, {"kind": "photo", "file": "a.jpg", "credit": "File, x"}, {"kind": "photo", "file": "b.jpg", "credit": "File, y"}, {"kind": "photo", "file": "c.jpg", "credit": "BBC"}]}
    monkeypatch.setattr(footage, "ask", lambda *a, **k: {"pictures": [{"seen": "buses", "fits": False}, {"seen": "bank", "fits": True}]})
    footage.drop_strangers(shots, {"stories": {"s": {"headline_ne": "Theft", "beat1": "b"}}}, tmp_path)
    assert [s.get("file") for s in shots["s"]] == [None, "b.jpg", "c.jpg"]


@pytest.mark.parametrize("words, kept", [("Fire in Havana port", "Fire in Havana port"), ("900 dead in Paris", "")])
def test_the_cover_says_only_what_the_story_says(monkeypatch, tmp_path, words, kept):
    (tmp_path / "production/shots").mkdir(parents=True)
    Image.new("RGB", (1200, 700)).save(tmp_path / "production/shots/a.jpg")
    monkeypatch.setattr(footage, "ask", lambda *a, **k: {"seen": "x", "pick": 1, "words": words})
    footage.cover("s", [{"kind": "photo", "file": "a.jpg", "credit": "BBC"}], [], {"headline_ne": "Fire in Havana port", "beat1": "A fire burns in the port of Havana."}, tmp_path)
    assert json.loads((tmp_path / "production/cover.json").read_text()) == {"words": kept, "credit": "BBC"} and (tmp_path / "production/cover.jpg").exists()


def test_a_word_that_is_wrong_tomorrow_is_sent_back():
    late = copy.deepcopy(STORY)
    late["beats"][1]["text"] = "The army says it will send more ships tomorrow."
    assert any("tomorrow" in p for p in problems(late, SOURCE))


def test_place_photos_are_used_only_when_somebody_looked(tmp_path, monkeypatch):
    from PIL import Image
    from pipeline import places
    def found(queries, isos, folder, n, used, most):
        for i in range(2):
            Image.new("RGB", (64, 36)).save(folder / f"{n}_{i}.jpg")
        return [{"src": f"/work/photos/{n}_{i}.jpg", "title": t, "credit": "c", "full_credit": "f", "page": "x/File:Y.jpg", "image": t} for i, t in enumerate(("Right", "Wrong"))]
    monkeypatch.setattr(places, "photos", found)
    monkeypatch.setattr(places, "wanted", lambda s: ["Right", "Wrong"])
    story = {"strap": "s", "countries": ["CU"], "beats": [{"text": "t"}]}
    def busy(*a, **k): raise RuntimeError("busy")
    for answer, kept in ((lambda *a, **k: {"pictures": [{"seen": "", "fits": True}, {"seen": "", "fits": False}]}, ["Right"]), (busy, [])):
        monkeypatch.setattr(places, "ask", answer)
        file = tmp_path / "story.json"
        file.write_text(json.dumps({"stories": [story, story | {"places": ["kept"]}]}))
        places.main(file)
        got = json.loads(file.read_text())["stories"]
        assert [p["title"] for p in got[0]["places"]] == kept and got[1]["places"] == ["kept"]


def test_reports_stand_where_no_picture_is(tmp_path):
    from PIL import Image
    story = {"source": "BBC", "headline": "Iran warns it is ready " * 9, "url": "u", "also": [{"source": "CNA", "title": "Iran says so", "url": "v"}, {"source": "Old", "url": "w"}]}
    cards = media.reports(story, tmp_path, 4, 3)
    assert [c["page"] for c in cards] == ["u", "v"] and media.reports(story, tmp_path, 4, 0) == []  # without a title there is no card
    with Image.open(tmp_path / "4_0.jpg") as long:  # the longest headline stays on the card
        assert long.size == (1296, 724) and min(long.convert("L").crop((40, 690, 1296, 724)).tobytes()) > 200
