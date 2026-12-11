"""Automated tests for MAI-Transcribe system."""

import io
import json
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.config import Settings
from app.db import Database
from app.exporters import SUPPORTED_FORMATS
from app.main import create_app
from app.media import MediaInfo


def make_test_settings(tmp_path: Path) -> Settings:
    return Settings(
        azure_speech_endpoint="https://example.cognitiveservices.azure.com",
        azure_speech_key="test-key",
        azure_speech_api_version="2025-10-15",
        mai_model="MAI-Transcribe-2.5",
        admin_path="test-portal-path",
        admin_username="superadmin",
        admin_password="super-secret-password",
        secret_key="test-hmac-secret-key",
        db_path=tmp_path / "test.db",
        temp_dir=tmp_path / "tmp",
        default_monthly_quota_minutes=60,
        retention_days=90,
        max_upload_mb=50,
        session_ttl_hours=24,
        remember_days=90,
        footer_text="Test Footer",
    )


def test_hidden_admin_path_and_no_admin_link_on_user_pages(tmp_path: Path):
    app = create_app(make_test_settings(tmp_path))
    with TestClient(app) as client:
        assert client.get("/admin").status_code == 404
        assert client.get("/test-portal-path").status_code == 200

        user_html = client.get("/").text
        assert "test-portal-path" not in user_html
        assert "管理員" not in user_html
        assert "MAI-Transcribe" not in user_html
        assert "Azure" not in user_html

        user_js = client.get("/static/app.js").text
        assert "test-portal-path" not in user_js
        assert "MAI-Transcribe" not in user_js

        site_info = client.get("/api/site-info").json()
        assert site_info["footer_text"] == "Test Footer"
        assert site_info["remember_days"] == 90


def test_admin_user_management_login_logs_transcribe_and_10_exports(tmp_path: Path):
    app = create_app(make_test_settings(tmp_path))
    with TestClient(app) as client:
        # 1. Admin login
        res = client.post(
            "/test-portal-path/api/login",
            json={"username": "superadmin", "password": "super-secret-password"},
        )
        assert res.status_code == 200

        # 2. Admin creates user
        res = client.post(
            "/test-portal-path/api/users",
            json={
                "username": "alice",
                "display_name": "Alice",
                "password": "alice-password",
                "monthly_quota_minutes": 10,
                "is_active": True,
            },
        )
        assert res.status_code == 200

        # 3. Failed user login + successful user login
        bad = client.post(
            "/api/login",
            json={"username": "alice", "password": "wrong"},
            headers={"X-Forwarded-For": "203.0.113.9"},
        )
        assert bad.status_code == 401

        good = client.post(
            "/api/login",
            json={"username": "alice", "password": "alice-password"},
            headers={"X-Forwarded-For": "203.0.113.10"},
        )
        assert good.status_code == 200

        # 4. Verify admin sees both login logs with IP
        logs_res = client.get("/test-portal-path/api/login-logs")
        assert logs_res.status_code == 200
        logs = logs_res.json()["logs"]
        assert len(logs) == 2
        assert logs[0]["ip_address"] == "203.0.113.10"
        assert logs[0]["success"] == 1
        assert logs[1]["ip_address"] == "203.0.113.9"
        assert logs[1]["success"] == 0

        # 5. Mock FFmpeg & Azure MAI-Transcribe-2.5 and transcribe a video
        fake_azure_result = {
            "durationMilliseconds": 12500,
            "combinedPhrases": [{"text": "你好，這是測試。"}],
            "phrases": [
                {
                    "speaker": 0,
                    "offsetMilliseconds": 500,
                    "durationMilliseconds": 3200,
                    "text": "你好，這是測試。",
                },
                {
                    "speaker": 1,
                    "offsetMilliseconds": 4000,
                    "durationMilliseconds": 2500,
                    "text": "收到，MAI-Transcribe-2.5 運作正常。",
                },
            ],
        }

        async def fake_extract(input_path: Path, output_path: Path) -> Path:
            output_path.write_bytes(b"fake-mp3")
            return output_path

        with (
            patch("app.main.probe_media", new=AsyncMock(return_value=MediaInfo(12.5, True, True))),
            patch("app.main.extract_audio_mp3", new=fake_extract),
            patch("app.main.transcribe_with_mai", new=AsyncMock(return_value=fake_azure_result)),
        ):
            t_res = client.post(
                "/api/transcribe",
                files={"file": ("demo_video.mp4", b"fake-mp4-bytes", "video/mp4")},
                data={"diarization": "true", "locales": "zh-TW", "phrases": "MAI-Transcribe-2.5"},
            )
            assert t_res.status_code == 200
            payload = t_res.json()
            assert payload["file_type"] == "video"
            assert payload["audio_duration_seconds"] == 12.5
            assert "model" not in payload
            assert payload["quota"]["used_seconds"] == 12.5
            log_id = payload["log_id"]

        # 6. Verify all 10 export formats
        for fmt in SUPPORTED_FORMATS:
            exp_res = client.get(f"/api/export/{log_id}/{fmt}")
            assert exp_res.status_code == 200, f"Export failed for {fmt}"
            if fmt == "docx":
                with zipfile.ZipFile(io.BytesIO(exp_res.content)) as zf:
                    assert "word/document.xml" in zf.namelist()
            elif fmt == "json":
                assert json.loads(exp_res.content)["durationMilliseconds"] == 12500
            else:
                assert "你好，這是測試。" in exp_res.text

        # 6b. Verify multi-select ZIP export & include_speaker=false
        zip_res = client.get(f"/api/export-zip/{log_id}?formats=txt,srt,docx,json")
        assert zip_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_res.content)) as zf:
            names = set(zf.namelist())
            assert names == {"demo_video.txt", "demo_video.srt", "demo_video.docx", "demo_video.json"}

        clean_vtt = client.get(f"/api/export/{log_id}/vtt?include_speaker=false")
        assert clean_vtt.status_code == 200
        assert "講者" not in clean_vtt.text
        assert "你好，這是測試。" in clean_vtt.text

        # 7. Verify admin usage logs include processing_ms
        usage_res = client.get("/test-portal-path/api/usage-logs")
        assert usage_res.status_code == 200
        u_logs = usage_res.json()["logs"]
        assert len(u_logs) == 1
        assert u_logs[0]["filename"] == "demo_video.mp4"
        assert u_logs[0]["model"] == "MAI-Transcribe-2.5"
        assert u_logs[0]["processing_ms"] >= 0

        # 8. User clears own history; user view is empty, but admin audit log & quota remain intact
        history_items = client.get("/api/history").json()["items"]
        assert len(history_items) == 1
        assert history_items[0]["has_speaker"] == 1
        clr = client.delete("/api/history")
        assert clr.status_code == 200
        assert clr.json()["cleared"] == 1
        assert len(client.get("/api/history").json()["items"]) == 0
        assert client.get(f"/api/export/{log_id}/txt").status_code == 400
        assert len(client.get("/test-portal-path/api/usage-logs").json()["logs"]) == 1
        assert client.get("/api/me").json()["quota"]["used_seconds"] == 12.5


def test_three_month_retention_cleanup(tmp_path: Path):
    settings = make_test_settings(tmp_path)
    app = create_app(settings)
    db = Database(settings.db_path)

    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO login_logs (username, ip_address, user_agent, success, reason, created_at)
            VALUES ('old_user', '1.1.1.1', 'ua', 1, 'ok', '2020-01-01T00:00:00Z')
            """
        )
        conn.execute(
            """
            INSERT INTO usage_logs (username, filename, file_type, audio_duration_seconds, processing_ms, model, status, created_at)
            VALUES ('old_user', 'old.mp3', 'audio', 10, 100, 'MAI-Transcribe-2.5', 'success', '2020-01-01T00:00:00Z')
            """
        )

    with TestClient(app) as client:
        client.post(
            "/test-portal-path/api/login",
            json={"username": "superadmin", "password": "super-secret-password"},
        )
        # Startup lifespan already purged old logs
        assert len(client.get("/test-portal-path/api/login-logs").json()["logs"]) == 0
        assert len(client.get("/test-portal-path/api/usage-logs").json()["logs"]) == 0


def test_single_speaker_word_timestamps_split():
    from app.exporters import extract_segments

    long_phrase_result = {
        "durationMilliseconds": 15000,
        "phrases": [
            {
                "offsetMilliseconds": 500,
                "durationMilliseconds": 14000,
                "text": "大家好，歡迎來到今天的課程。我們今天要介紹語音轉文字！",
                "words": [
                    {"text": "大家好，", "offsetMilliseconds": 500, "durationMilliseconds": 1000},
                    {"text": "歡迎來到", "offsetMilliseconds": 1600, "durationMilliseconds": 1200},
                    {"text": "今天的課程。", "offsetMilliseconds": 2900, "durationMilliseconds": 1500},
                    {"text": "我們今天要", "offsetMilliseconds": 5000, "durationMilliseconds": 1400},
                    {"text": "介紹語音轉文字！", "offsetMilliseconds": 6500, "durationMilliseconds": 2000},
                ],
            }
        ],
    }
    segs = extract_segments(long_phrase_result, include_speaker=False)
    assert len(segs) == 2
    assert segs[0].text == "大家好，歡迎來到今天的課程。"
    assert segs[0].start_ms == 500
    assert segs[0].end_ms == 4400
    assert segs[1].text == "我們今天要介紹語音轉文字！"
    assert segs[1].start_ms == 5000
    assert segs[1].end_ms == 8500


def test_combined_phrases_multiline_proportional_timing():
    from app.exporters import extract_segments

    result = {
        "durationMilliseconds": 10000,
        "combinedPhrases": [
            {"text": "第一句測試。\n第二句也來測試一下。"}
        ],
    }
    segs = extract_segments(result, include_speaker=False)
    assert len(segs) == 2
    assert segs[0].text == "第一句測試。"
    assert segs[0].start_ms == 0
    assert 0 < segs[0].end_ms < 10000
    assert segs[1].text == "第二句也來測試一下。"
    assert segs[1].start_ms == segs[0].end_ms
    assert segs[1].end_ms == 10000


def test_chinese_script_conversion():
    from app.azure_transcribe import convert_chinese_script

    sample = {
        "combinedPhrases": [{"text": "语音转文字测试，繁体与简体转换。"}],
        "phrases": [
            {
                "text": "语音转文字测试，繁体与简体转换。",
                "words": [{"text": "语音", "offsetMilliseconds": 0, "durationMilliseconds": 500}],
            }
        ],
    }
    trad = convert_chinese_script(json.loads(json.dumps(sample)), "traditional")
    assert "語音轉文字測試" in trad["phrases"][0]["text"]
    assert trad["phrases"][0]["words"][0]["text"] == "語音"

    simp = convert_chinese_script(trad, "simplified")
    assert "语音转文字测试" in simp["phrases"][0]["text"]
    assert simp["phrases"][0]["words"][0]["text"] == "语音"


def test_total_vs_monthly_quota_modes(tmp_path: Path):
    settings = make_test_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        # Admin login
        assert (
            client.post(
                "/test-portal-path/api/login",
                json={"username": "superadmin", "password": "super-secret-password"},
            ).status_code
            == 200
        )

        # Create user with total quota (1 minute = 60 seconds)
        res = client.post(
            "/test-portal-path/api/users",
            json={
                "username": "total_user",
                "display_name": "Total User",
                "password": "total-password",
                "monthly_quota_minutes": 1,
                "quota_type": "total",
                "is_active": True,
            },
        )
        assert res.status_code == 200
        created = res.json()["user"]
        assert created["quota_type"] == "total"
        user_id = created["id"]

        # User login and check /api/me
        assert (
            client.post(
                "/api/login",
                json={"username": "total_user", "password": "total-password"},
            ).status_code
            == 200
        )
        me = client.get("/api/me").json()
        assert me["quota"]["quota_type"] == "total"
        assert me["quota"]["year_month"] is None
        assert me["quota"]["quota_seconds"] == 60.0
        assert me["quota"]["remaining_seconds"] == 60.0

        # Reserve across different months: total quota accumulates globally
        db = Database(settings.db_path)
        ok1, q1 = db.reserve_quota(user_id, 25.0, "2026-11")
        assert ok1 is True
        assert q1["used_seconds"] == 25.0
        assert q1["remaining_seconds"] == 35.0

        ok2, q2 = db.reserve_quota(user_id, 20.0, "2026-12")
        assert ok2 is True
        assert q2["used_seconds"] == 45.0
        assert q2["remaining_seconds"] == 15.0

        # Exceeding remaining total quota fails via /api/transcribe with total-quota message
        with patch("app.main.probe_media", new=AsyncMock(return_value=MediaInfo(20.0, False, True))):
            fail_res = client.post(
                "/api/transcribe",
                files={"file": ("too_long.mp3", b"fake-mp3", "audio/mpeg")},
            )
            assert fail_res.status_code == 403
            assert "總配額不足" in fail_res.json()["detail"]

        # Refund works for total quota
        db.refund_quota(user_id, 20.0, "2026-12")
        status_after = db.get_user_quota_status(user_id)
        assert status_after["used_seconds"] == 25.0
        assert status_after["remaining_seconds"] == 35.0

        # Admin switches user to monthly quota
        upd = client.patch(
            f"/test-portal-path/api/users/{user_id}",
            json={"quota_type": "monthly", "monthly_quota_minutes": 2},
        )
        assert upd.status_code == 200
        assert upd.json()["user"]["quota_type"] == "monthly"
        me_after = client.get("/api/me").json()
        assert me_after["quota"]["quota_type"] == "monthly"
        assert me_after["quota"]["quota_seconds"] == 120.0


def test_light_theme_default_and_toggle_present(tmp_path: Path):
    app = create_app(make_test_settings(tmp_path))
    with TestClient(app) as client:
        user_html = client.get("/").text
        admin_html = client.get("/test-portal-path").text
        css = client.get("/static/style.css").text
        assert 'id="theme-toggle-btn"' in user_html
        assert 'id="open-login-btn"' in user_html
        assert 'id="landing-view"' in user_html
        assert '保留 3 個月' in user_html
        assert '僅用於處理非機密內容' in user_html
        assert 'id="theme-toggle-btn"' in admin_html
        assert '[data-theme="dark"]' in css
        assert client.get("/image/1.png").status_code == 200
        assert client.get("/image/2.png").status_code == 200
        assert client.get("/image/3.png").status_code == 200
        assert client.get("/image/4.png").status_code == 200



