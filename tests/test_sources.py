import json

import httpx

RAW = """The Project Gutenberg eBook of Meditations
Title: Meditations
Author: Marcus Aurelius

*** START OF THE PROJECT GUTENBERG EBOOK MEDITATIONS ***
Produced by Someone

THE FIRST BOOK

""" + "\n\n".join(f"Paragraph {i} " + "word " * 120 for i in range(60)) + """

*** END OF THE PROJECT GUTENBERG EBOOK MEDITATIONS ***
License text that must disappear."""


def test_strip_and_split_gutenberg():
    from clipper.ingest.books import split_parts, strip_gutenberg
    body, meta = strip_gutenberg(RAW)
    assert meta == {"title": "Meditations", "author": "Marcus Aurelius"}
    assert "START OF" not in body and "License text" not in body and "Produced by" not in body
    parts = split_parts(body, 2000)
    assert len(parts) >= 3 and all(len(p.split()) >= 600 for p in parts)
    assert "THE FIRST BOOK" not in parts[0]  # samotné nadpisy se zahodí


def test_books_poll_adds_one_part_per_day(tmp_path, monkeypatch):
    from clipper.config import BooksConfig, BookSource, ClientConfig, Sources
    from clipper.db import Video, VideoStatus, session
    from clipper.download import video_dir
    from clipper.ingest import books
    monkeypatch.setattr(books.httpx, "get", lambda url, **k: httpx.Response(
        200, text=RAW, request=httpx.Request("GET", url)))
    cfg = ClientConfig(name="st", mode="explainer", sources=Sources(books=BooksConfig(
        enabled=True, parts_per_day=1, words_per_part=2000, items=[BookSource(gutenberg_id=2680)])))
    assert books.poll(cfg) == 1
    assert books.poll(cfg) == 0  # denní limit
    with session() as s:
        v = s.get(Video, "book:2680:000")
        assert v.status == VideoStatus.TRANSCRIBED and v.title == "Meditations by Marcus Aurelius"
    t = json.loads((video_dir("book:2680:000") / "transcript.json").read_text())
    assert t["segments"] and t["words"]


def test_wiki_article_cleanup_and_topic_queue(monkeypatch):
    from clipper.config import ClientConfig, ExplainerConfig, WikiConfig, get_settings
    monkeypatch.setenv("WIKIMEDIA_CONTACT", "test@example.com")
    get_settings.cache_clear()
    from clipper.explainer import wiki
    extract = "Intro text. " * 900 + "\n\n== History ==\nStory.\n\n== References ==\nRef 1\nRef 2"

    def fake_get(url, params=None, headers=None, **k):
        assert "test@example.com" in headers["User-Agent"]  # kontakt podle pravidel Wikimedie
        title = params["titles"]
        page = ({"title": title, "missing": True} if title == "Nope"
                else {"title": title, "fullurl": f"https://en.wikipedia.org/wiki/{title}", "extract": extract})
        return httpx.Response(200, json={"query": {"pages": [page]}}, request=httpx.Request("GET", url))
    monkeypatch.setattr(wiki.httpx, "get", fake_get)
    art = wiki.fetch_article("Nintendo")
    assert "References" not in art.text and "History" in art.text
    cfg = ClientConfig(name="c", mode="explainer",
                       explainer=ExplainerConfig(wiki=WikiConfig(enabled=True, topics=["Nope", "Nintendo"])))
    assert wiki.choose_article(cfg).title == "Nintendo"  # neexistující článek se přeskočí


def test_cleanup_removes_old_published_files(tmp_path):
    from datetime import timedelta

    from clipper.cleanup import cleanup
    from clipper.db import Clip, ClipKind, ClipStatus, Post, PostStatus, Video, VideoStatus, session, utcnow
    old = tmp_path / "old.mp4"
    new = tmp_path / "new.mp4"
    for f in (old, new, old.with_suffix(".voice.mp3")):
        f.write_bytes(b"x")
    with session() as s:
        s.add(Video(id="v", client="c", source="x", status=VideoStatus.DONE))
        for cid, f, days in ((1, old, 40), (2, new, 5)):
            s.add(Clip(id=cid, video_id="v", idx=cid, kind=ClipKind.SHORT, start=0, end=1,
                       file_path=str(f), status=ClipStatus.PUBLISHED))
            s.add(Post(clip_id=cid, client="c", scheduled_at=utcnow() - timedelta(days=days),
                       status=PostStatus.PUBLISHED))
        s.commit()
    cleanup()
    assert not old.exists() and not old.with_suffix(".voice.mp3").exists() and new.exists()
    with session() as s:
        assert s.get(Clip, 1).file_path == "" and s.get(Clip, 2).file_path == str(new)


def test_wiki_interest_and_trend():
    from clipper.explainer.wiki import interest

    assert interest([]) == (0.0, 1.0)
    avg, trend = interest([100] * 46 + [300] * 14)  # posledních 14 dní 3× víc
    assert round(avg) == 147 and round(trend, 2) == 3.0
    assert interest([50] * 60)[1] == 1.0


def test_rank_topics_by_views_trend_and_redirects(monkeypatch):
    from clipper.explainer import wiki

    def fake_get(params):  # Facebook → přesměrování na Meta Platforms, Foo = rozcestník
        return {"query": {"redirects": [{"from": "Facebook", "to": "Meta Platforms"}],
                          "pages": [{"title": "Meta Platforms"}, {"title": "Nokia"}, {"title": "Obscure Co"},
                                    {"title": "Foo", "pageprops": {"disambiguation": ""}},
                                    {"title": "Enron"}, {"title": "Missing", "missing": True}]}}

    views = {"Meta Platforms": [5000] * 60, "Nokia": [800] * 46 + [4000] * 14,  # Nokia je zrovna ve zprávách
             "Obscure Co": [20] * 60, "Enron": [3000] * 60}
    monkeypatch.setattr(wiki, "_get", fake_get)
    monkeypatch.setattr(wiki, "pageviews", lambda t: views[t])
    out = wiki.rank_topics(["Obscure Co", "Facebook", "Foo", "Nokia", "Enron", "Missing"], {"enron"}, 200)
    assert out == ["Meta Platforms", "Nokia", "Obscure Co"]  # Enron už byl; málo čtené až na konec
    assert wiki._canonical(["Facebook", "Foo"]) == {"Facebook": "Meta Platforms", "Foo": None}
