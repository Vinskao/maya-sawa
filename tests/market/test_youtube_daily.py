"""2026-11-16: approved daily readings go from the database's audio to YouTube, once each, with only the newest MP4 kept."""
from pathlib import Path
import json
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from sqlalchemy import create_engine

from maya_sawa.databases.youtube_db import YoutubeDatabase
from maya_sawa.services import youtube_daily as yd


def row(day, title="標題", status="approved", **extra):
    return {"id": f"id-{day}", "day": day, "title": title, "status": status, "content": "朗讀稿。", "reading": "## 小節\n\n閱讀版內容",
            "sources": ["https://example.com/a", "stock:2330:2"], **extra}


class Audio:
    def __init__(self, ready):
        self.ready = ready

    def audio(self, product_type, code, revision):
        return (b"MP3:" + code.encode(), "audio/mpeg") if code in self.ready else None

    def voice(self, product_type, code, revision):
        return {"15": "duo:uiobbeci:maya-pending", "14": "zh-CN-XiaoyiNeural"}.get(code[-2:], "zh-CN-Xiaoqi:DragonHDFlashLatestNeural")


class Client:
    def __init__(self):
        self.calls = []

    def upload(self, mp4, meta, privacy):
        self.calls.append((mp4, meta["title"], privacy))
        return f"vid{len(self.calls)}"


@pytest.fixture
def db():
    return YoutubeDatabase(create_engine("sqlite://"))


def daily(db, ready, client=None, **kw):
    return yd.YoutubeDaily(db, Audio(ready), client or Client(), builder=lambda mp3, voice="": b"MP4(" + mp3 + b"," + voice.encode() + b")", **kw)


ROWS = [row("2026-11-14"), row("2026-11-15"), row("2026-11-16"), row("2026-11-13")]
ALL = {r["id"] for r in ROWS}


def test_configured_only_with_all_credentials_and_the_switch():
    env = {"YOUTUBE_CLIENT_ID": "a", "YOUTUBE_CLIENT_SECRET": "b", "YOUTUBE_REFRESH_TOKEN": "c"}
    assert not yd.configured(env) and not yd.configured({**env, "YOUTUBE_UPLOAD_ENABLED": "false"})
    assert yd.configured({**env, "YOUTUBE_UPLOAD_ENABLED": "true"}) and not yd.configured({"YOUTUBE_UPLOAD_ENABLED": "true"})


def test_privacy_defaults_to_private_and_a_typo_never_publishes():
    assert yd.privacy({}) == "private" and yd.privacy({"YOUTUBE_PRIVACY": "Public"}) == "public" and yd.privacy({"YOUTUBE_PRIVACY": "pubic"}) == "private"


def test_metadata_title_description_and_site_link():
    meta = yd.metadata(row("2026-11-16", title="折現率壓力"))
    assert meta["title"] == "11/16｜折現率壓力" and "閱讀版內容" in meta["description"]
    assert "https://tymultiverse.cc/work/daily-reading-2026-11-16" in meta["description"] and "https://example.com/a" in meta["description"]
    assert "https://tymultiverse.cc/feedback/youtube/reading-2026-11-16" in meta["description"]
    assert "stock:2330" not in meta["description"] and "不構成投資建議" in meta["description"]
    assert len(yd.metadata(row("2026-11-16", title="長" * 300))["title"]) == 100


def test_first_run_uploads_only_the_newest_three_oldest_first_and_records_each(db):
    client = Client()
    job = daily(db, ALL, client)
    out = [job.process_one(ROWS) for _ in range(4)]
    assert out == [("2026-11-14", "vid1"), ("2026-11-15", "vid2"), ("2026-11-16", "vid3"), None]
    assert {d: v[0] for d, v in db.uploaded().items()} == {"2026-11-14": "vid1", "2026-11-15": "vid2", "2026-11-16": "vid3"} and len(client.calls) == 3


def test_a_day_is_never_uploaded_twice_across_restarts(db):
    daily(db, ALL).process_one(ROWS)
    again = daily(db, ALL)
    assert [again.process_one(ROWS) for _ in range(3)][-1] is None and len(db.uploaded()) == 3


def test_only_the_latest_episodes_mp4_is_kept_in_the_database(db):
    job = daily(db, ALL)
    for _ in range(3):
        job.process_one(ROWS)
    assert db.latest() == ("2026-11-16", b"MP4(MP3:id-2026-11-16,zh-CN-Xiaoqi:DragonHDFlashLatestNeural)")


def test_postgres_latest_video_stages_binary_in_bounded_writes():
    db = YoutubeDatabase(None)
    db.sessions = MagicMock()
    session = db.sessions.begin.return_value.__enter__.return_value
    connection = session.connection.return_value
    connection.dialect.name = "postgresql"
    driver = connection.connection.driver_connection
    blob = driver.lobject.return_value
    blob.oid = 42
    video = b"\x00" * (3 * 1024 * 1024 + 1)

    db.save_latest("2026-11-24", video)

    chunks = [call.args[0] for call in blob.write.call_args_list]
    assert chunks and max(map(len, chunks)) <= 1024 * 1024
    assert b"".join(chunks) == video
    blob.close.assert_called_once()
    statements = [str(call.args[0]) for call in session.execute.call_args_list]
    assert "lo_get" in statements[1] and "lo_unlink" in statements[2]
    session.add.assert_not_called()


def test_audio_not_ready_yet_is_retried_later_and_unapproved_days_are_ignored(db):
    rows = ROWS + [row("2026-11-17", status="pending")]
    job = daily(db, {"id-2026-11-14"})
    assert job.process_one(rows) == ("2026-11-14", "vid1")      # only this one has narration yet
    assert job.process_one(rows) is None                          # the others wait for their audio
    assert set(db.uploaded()) == {"2026-11-14"}                   # and the pending (unapproved) day never uploads


def test_clip_order_and_names_follow_the_learn_page_player():
    assert [yd.clip_order(i) for i in range(10)] == [0, 1, 2, 0, 3, 4, 0, 5, 6, 0]
    assert [yd.clip_name("maya", i) for i in range(4)] == ["reporter.mp4", "reporter2.mp4", "reporter3.mp4", "reporter.mp4"]
    assert yd.clip_name("duo:uiobbeci:maya-pending", 3) == "reporterDuoUiobbeci.mp4"
    assert yd.fallback_clip("duo:uiobbeci:maya-pending") == "reporterDuo.mp4" and yd.fallback_clip("maya") == "reporter.mp4"


def test_the_presenter_follows_the_stored_voice_exactly_like_the_learn_page():
    maya, uiobbeci, duo = "zh-CN-Xiaoqi:DragonHDFlashLatestNeural", "zh-CN-XiaoyiNeural", "duo:uiobbeci:maya-pending"
    assert [yd.presenter_for_voice(v) for v in (maya, uiobbeci, duo, "zh-CN-Xiaoxiao2:DragonHDFlashLatestNeural", "test:duo", "something-new")] ==         ["chin", "uiobbeci", "duo", "uiobbeci", "duo", "chin"]
    assert {yd.clip_name(uiobbeci, i) for i in range(30)} == {"reporterUiobbeci.mp4"}   # never a Maya clip on a Uiobbeci episode
    assert {yd.clip_name(maya, i) for i in range(30)} == {"reporter陳子晴.mp4"}   # the Xiaoqi voice is Chin since 2026-12-08
    assert yd.fallback_clip(uiobbeci) is None


def test_a_missing_uiobbeci_clip_fails_the_upload_instead_of_showing_another_presenter(tmp_path):
    def boom(name):
        raise RuntimeError("404")
    with pytest.raises(RuntimeError):
        yd.build_mp4(b"x", "zh-CN-XiaoyiNeural", fetch=boom, run=lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="3"))


def test_uiobbeci_episodes_uploaded_with_a_maya_look_are_uploaded_again_but_correct_ones_are_not(db):
    db.record("2026-11-14", "wrong", "private", "t", version=yd.VIDEO_VERSION)   # Xiaoyi voice, uploaded with Maya clips
    db.record("2026-11-15", "duo-ok", "private", "t", version=yd.VIDEO_VERSION)
    db.record("2026-11-16", "maya-ok", "private", "t", version=yd.VIDEO_VERSION)
    job = daily(db, ALL)
    assert job.process_one(ROWS)[0] == "2026-11-14" and job.process_one(ROWS) is None
    assert db.uploaded()["2026-11-14"][1] == yd.VIDEO_VERSION + "-uiobbeci" and db.uploaded()["2026-11-15"][0] == "duo-ok"


def test_only_the_public_presenter_clips_are_ever_requested():
    names = {yd.clip_name(v, i) for v in ("zh-CN-Xiaoqi:DragonHDFlashLatestNeural", "zh-CN-XiaoyiNeural", "duo:uiobbeci:maya-pending") for i in range(60)}
    assert all(n.startswith("reporter") and "prison" not in n for n in names)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_the_video_shows_only_the_top_half_like_the_public_learn_page(tmp_path):
    mp3 = tmp_path / "t.mp3"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", str(mp3)], capture_output=True, check=True)

    def clip(name):  # top half red, bottom half blue, 1280x720
        out = tmp_path / name
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=red:s=1280x360:d=2:r=15", "-f", "lavfi", "-i", "color=c=blue:s=1280x360:d=2:r=15",
                        "-filter_complex", "[0][1]vstack", "-pix_fmt", "yuv420p", str(out)], capture_output=True, check=True)
        return out.read_bytes()
    (tmp_path / "o.mp4").write_bytes(yd.build_mp4(mp3.read_bytes(), "maya", fetch=clip))
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(tmp_path / "o.mp4"), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    assert len(raw) == 1920 * 540 * 3                      # exactly the 32:9 frame, nothing added around it

    def pixel(x, y):
        i = (y * 1920 + x) * 3
        return tuple(raw[i:i + 3])
    for y in (20, 270, 520):                               # the whole frame is the clip's red top half, never the blue bottom half
        r, g, b = pixel(960, y)
        assert r > 200 and b < 60


def test_an_episode_uploaded_with_an_older_video_version_is_uploaded_again(db):
    db.record("2026-11-16", "old", "private", "t", version="cover")
    job = daily(db, ALL)
    assert job.process_one(ROWS)[0] == "2026-11-14"           # the cover-era upload of 11/16 is redone too, in order
    assert [job.process_one(ROWS) for _ in range(3)][1][0] == "2026-11-16"
    assert db.uploaded()["2026-11-16"][1] == yd.video_version("zh-CN-Xiaoqi:DragonHDFlashLatestNeural")


def test_mp4_build_fails_loudly_when_ffmpeg_does_not_produce_a_video():
    fake = lambda cmd, **kw: SimpleNamespace(returncode=1, stdout="3")
    with pytest.raises(RuntimeError):
        yd.build_mp4(b"x", "maya", fetch=lambda name: b"clip", run=fake)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_real_ffmpeg_plays_the_presenter_clips_in_order_under_the_audio(tmp_path):
    mp3 = tmp_path / "t.mp3"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=5", str(mp3)], capture_output=True, check=True)
    asked = []

    def clip(name):
        asked.append(name)
        out = tmp_path / f"{name}"
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=gray:s=640x480:d=2:r=15", "-pix_fmt", "yuv420p", str(out)], capture_output=True, check=True)
        return out.read_bytes()
    mp4 = yd.build_mp4(mp3.read_bytes(), "maya", fetch=clip)
    assert asked == ["reporter.mp4", "reporter2.mp4"]      # each 2 s clip plays forward and back (4 s): two cover 5 s, in the site's order
    (tmp_path / "o.mp4").write_bytes(mp4)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height", "-of", "json", str(tmp_path / "o.mp4")],
                           capture_output=True, text=True).stdout
    streams = json.loads(probe)["streams"]
    assert {s["codec_name"] for s in streams} >= {"h264", "aac"} and any(s.get("width") == 1920 and s.get("height") == 540 for s in streams)


def test_client_refreshes_the_token_then_uploads_with_the_resumable_protocol():
    seen = []

    def handler(request: httpx.Request):
        seen.append((request.method, str(request.url).split("?")[0], request.headers.get("authorization")))
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "tok"})
        if request.method == "POST":
            body = json.loads(request.content)
            assert body["status"] == {"privacyStatus": "private", "selfDeclaredMadeForKids": False}
            return httpx.Response(200, headers={"Location": "https://upload.example/session1"})
        return httpx.Response(200, json={"id": "abc123"})
    client = yd.YouTubeClient("id", "secret", "refresh", http=httpx.Client(transport=httpx.MockTransport(handler)))
    assert client.upload(b"mp4bytes", {"title": "t", "description": "d"}, "private") == "abc123"
    assert [s[0] for s in seen] == ["POST", "POST", "PUT"] and seen[1][2] == "Bearer tok"


# 2026-11-17: on the one-vCPU node ffmpeg ran past its 30-minute limit, starved /healthz, and kubelet killed maya-sawa.
def test_ffmpeg_runs_at_the_lowest_cpu_priority_with_the_fastest_preset(monkeypatch):
    monkeypatch.setattr(yd.shutil, "which", lambda name: "/usr/bin/nice" if name == "nice" else None)
    cmd = yd.ffmpeg_command("a.mp3", "p.txt", "o.mp4")
    assert cmd[:4] == ["nice", "-n", "19", "ffmpeg"]
    assert cmd[cmd.index("-preset") + 1] == "ultrafast"


def test_ffmpeg_runs_without_nice_where_nice_is_missing(monkeypatch):
    monkeypatch.setattr(yd.shutil, "which", lambda name: None)
    assert yd.ffmpeg_command("a.mp3", "p.txt", "o.mp4")[0] == "ffmpeg"


def test_a_slow_encode_gets_three_hours_before_it_is_abandoned():
    seen = {}

    def fake(cmd, **kw):
        if cmd[0] != "ffprobe": seen["timeout"] = kw.get("timeout")
        return SimpleNamespace(returncode=1, stdout="3")
    with pytest.raises(RuntimeError):
        yd.build_mp4(b"x", "maya", fetch=lambda name: b"clip", run=fake)
    assert seen["timeout"] >= 3 * 3600


def test_after_a_failure_the_loop_waits_an_hour_instead_of_ten_minutes():
    assert yd.retry_delay_seconds(0) == 600
    assert yd.retry_delay_seconds(1) == 3600 and yd.retry_delay_seconds(5) == 3600


CHIN = "zh-CN-Xiaoqi:DragonHDFlashLatestNeural"


def test_chin_episodes_use_his_clip_and_the_logo_until_the_clip_exists():
    assert yd.presenter_for_voice(CHIN) == "chin" and yd.presenter_for_voice("something-new") == "chin"
    assert {yd.clip_name(CHIN, i) for i in range(30)} == {"reporter陳子晴.mp4"}
    assert yd.video_version(CHIN) == yd.VIDEO_VERSION   # former Maya uploads of this voice are not uploaded again
    asked, commands = [], []

    def fetch(name):
        asked.append(name)
        if name == "reporter陳子晴.mp4":
            raise RuntimeError("404")
        return b"logo"

    def run(cmd, **kw):
        commands.append(cmd)
        if cmd[0] == "ffprobe":
            return SimpleNamespace(returncode=0, stdout="3")
        Path(cmd[-1]).write_bytes(b"video")
        return SimpleNamespace(returncode=0, stdout="")
    assert yd.build_mp4(b"x", CHIN, fetch=fetch, run=run) == b"video"
    assert asked == ["reporter陳子晴.mp4", yd.LOGO]
    encode = commands[-1]
    assert "-loop" in encode and "-shortest" in encode and not {"concat"} & set(encode)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_each_clip_plays_forward_then_backward_like_the_learn_page(tmp_path):
    # 2026-12-08: the Learn page plays every clip forward, then in reverse, then the next clip; YouTube jumped instead.
    mp3 = tmp_path / "t.mp3"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3", str(mp3)], capture_output=True, check=True)

    def clip(name):  # brightness rises over 2 s: dark first frame, bright last frame
        out = tmp_path / "src.mp4"
        subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=320x180:d=2:r=15", "-vf", "geq=lum='T*120':cb=128:cr=128",
                        "-pix_fmt", "yuv420p", str(out)], capture_output=True, check=True)
        return out.read_bytes()
    (tmp_path / "o.mp4").write_bytes(yd.build_mp4(mp3.read_bytes(), CHIN, fetch=clip))

    def brightness(at):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(at), "-i", str(tmp_path / "o.mp4"), "-frames:v", "1", "-f", "rawvideo",
                              "-pix_fmt", "gray", "-"], capture_output=True).stdout
        return sum(raw) / len(raw)
    start, turn, after_end, back = brightness(0.1), brightness(1.9), brightness(2.1), brightness(2.9)
    assert turn > start + 60
    assert after_end > turn - 30            # right after the end it is still bright: no jump back to the dark first frame
    assert back < turn - 40                 # and then it darkens smoothly as the clip runs backward


def test_maya_is_known_by_the_new_voice_and_the_former_one():
    from maya_sawa.services.market_presenters import presenter_for_voice
    for voice in ("zh-CN-XiaomoNeural", "zh-CN-XiaoxiaoNeural"):  # changed 2026-12-27; episodes already recorded are kept
        assert yd.presenter_for_voice(voice) == "maya" == presenter_for_voice(voice)["id"]
        assert yd.clip_name(voice, 0) == yd.clip_name("zh-CN-XiaomoNeural", 0)
