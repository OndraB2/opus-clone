import subprocess

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path):
    (tmp_path / "config" / "clients").mkdir(parents=True)
    (tmp_path / "config" / "clients" / "ch.yaml").write_text(
        'display_name: "Kanál"\ncolor: "#FFD400"\nmode: explainer\npublish: {enabled: true}\n')
    from clipper.web.app import app
    return TestClient(app)


def _seed(tmp_path, file_path=None):
    from clipper.config import get_settings
    from clipper.db import Clip, ClipKind, ClipStatus, Video, VideoStatus, session
    video = get_settings().data_dir / "videos" / "v" / "short_1.mp4"
    video.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=90x160:r=10:d=3",
                    "-c:v", "libx264", "-preset", "ultrafast", str(video)], check=True)
    with session() as s:
        s.add(Video(id="v", client="ch", source="x", title="Zdroj", status=VideoStatus.DONE))
        s.add(Clip(id=1, video_id="v", idx=1, kind=ClipKind.SHORT, start=0, end=3, title="Klip",
                   file_path=str(file_path or video.resolve()), status=ClipStatus.AWAITING_APPROVAL))
        s.commit()


def test_pages_render_on_empty_db(client):
    for path in ["/", "/?den=2", "/schvalovani", "/plan", "/zdroje", "/naklady"]:
        r = client.get(path)
        assert r.status_code == 200, path
        assert "Vysílací plán" in client.get("/").text


def test_approve_via_panel_uses_pipeline_decide(client, tmp_path):
    from clipper.db import Clip, ClipStatus, session
    _seed(tmp_path)
    assert "Klip" in client.get("/schvalovani").text
    r = client.post("/klipy/1/rozhodnuti", data={"rozhodnuti": "schvalit"}, headers={"HX-Request": "true"})
    assert r.status_code == 200 and "Schváleno" in r.text
    with session() as s:
        assert s.get(Clip, 1).status == ClipStatus.APPROVED


def test_media_range_and_path_guard(client, tmp_path):
    _seed(tmp_path)
    r = client.get("/media/1", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and r.headers["content-range"].startswith("bytes 0-99/")
    assert client.get("/thumb/1").headers["content-type"] == "image/jpeg"


def test_media_refuses_files_outside_data(client, tmp_path):
    outside = tmp_path / "secret.mp4"
    outside.write_bytes(b"x")
    _seed(tmp_path, file_path=outside)
    assert client.get("/media/1").status_code == 404


def test_income_form_records_cost(client):
    from clipper.costs import Cost
    from clipper.db import select, session
    r = client.post("/naklady/prijem", data={"castka": "230", "kanal": "ch", "mena": "CZK", "poznamka": "YT"},
                    follow_redirects=False)
    assert r.status_code == 303
    with session() as s:
        c = s.exec(select(Cost).where(Cost.service == "income")).one()
        assert c.client == "ch" and abs(c.amount_usd - 10.0) < 1e-6  # 230 Kč / 23 Kč za $


def test_post_links_per_platform():
    import json
    from datetime import UTC, datetime

    from clipper.db import Clip, ClipKind, Post
    from clipper.web.app import post_links

    resp = {"results": [
        {"platform": "youtube", "success": True, "platform_post_id": "abc123"},
        {"platform": "instagram", "success": False, "error": "session invalidated"},
        {"platform": "tiktok", "skipped": True},
    ]}
    p = Post(clip_id=1, client="x", scheduled_at=datetime.now(UTC), response=json.dumps(resp))
    long = Clip(video_id="v", idx=0, start=0, end=600, kind=ClipKind.LONGFORM)
    links = post_links(p, long)
    assert [(l["name"], l["ok"]) for l in links] == [("YouTube", True), ("Instagram", False)]
    assert links[0]["url"] == "https://youtube.com/watch?v=abc123"
    assert "session" in links[1]["error"]
    short = Clip(video_id="v", idx=0, start=0, end=50, kind=ClipKind.SHORT)
    assert post_links(p, short)[0]["url"] == "https://youtube.com/shorts/abc123"
