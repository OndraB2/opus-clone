from datetime import UTC, datetime

from clipper.ingest.discover import Episode, Podcast, parse_duration, parse_feed

FEED = b"""<?xml version="1.0"?>
<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
<item><title>New founder interview</title><guid>g-1</guid>
 <pubDate>Mon, 02 Nov 2026 10:00:00 -0000</pubDate><itunes:duration>1:23:20</itunes:duration>
 <description>How she built a $100M company</description>
 <enclosure url="https://cdn.example.com/ep1.mp3?x=1" type="audio/mpeg"/></item>
<item><title>Old episode</title><guid>g-0</guid>
 <pubDate>Mon, 05 Oct 2026 10:00:00 -0000</pubDate>
 <enclosure url="https://cdn.example.com/ep0.mp3" type="audio/mpeg"/></item>
<item><title>Video only</title><pubDate>Mon, 02 Nov 2026 10:00:00 -0000</pubDate>
 <enclosure url="https://cdn.example.com/ep.mp4" type="video/mp4"/></item>
</channel></rss>"""


def test_parse_duration_formats():
    assert parse_duration("4980") == 4980
    assert parse_duration("1:23:20") == 5000
    assert parse_duration("45:30") == 2730
    assert parse_duration("") is None and parse_duration("abc") is None


def test_parse_feed_filters_old_and_non_audio():
    eps = parse_feed(FEED, Podcast("Pod", "https://f", 3), since=datetime(2026, 10, 30, tzinfo=UTC))
    assert len(eps) == 1
    e = eps[0]
    assert e.title == "New founder interview" and e.duration == 5000 and e.rank == 3
    assert e.url.startswith("https://cdn.example.com/ep1.mp3")


def test_video_id_stable_from_guid():
    kw = dict(podcast="p", title="t", description="", published=datetime.now(UTC), duration=None, rank=1)
    a = Episode(url="https://a/1.mp3", guid="same", **kw)
    b = Episode(url="https://tracking.example/redirect/1.mp3", guid="same", **kw)
    assert a.video_id == b.video_id and a.video_id.startswith("pod:")
