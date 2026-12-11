"""FastAPI application for MAI-Transcribe-2.5 multi-user transcription and admin portal."""

import asyncio
import contextlib
import hmac
import json
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.auth import create_session_token, extract_client_ip, verify_password, verify_session_token
from app.azure_transcribe import convert_chinese_script, transcribe_with_mai
from app.config import Settings, get_settings
from app.db import Database, current_year_month
from app.exporters import SUPPORTED_FORMATS, extract_segments, render_export, render_export_zip
from app.media import extract_audio_mp3, probe_media

STATIC_DIR = Path(__file__).resolve().parent / "static"
IMAGE_DIR = Path(__file__).resolve().parent.parent / "image"
USER_COOKIE = "mai_user_session"
ADMIN_COOKIE = "mai_admin_session"


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=200)
    remember_me: bool = True


class CreateUserRequest(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=4, max_length=200)
    display_name: str = Field(default="", max_length=100)
    monthly_quota_minutes: int = Field(default=60, ge=0, le=100000)
    quota_type: Literal["monthly", "total"] = "monthly"
    is_active: bool = True


class UpdateUserRequest(BaseModel):
    display_name: Optional[str] = Field(default=None, max_length=100)
    password: Optional[str] = Field(default=None, min_length=4, max_length=200)
    monthly_quota_minutes: Optional[int] = Field(default=None, ge=0, le=100000)
    quota_type: Optional[Literal["monthly", "total"]] = None
    is_active: Optional[bool] = None


def create_app(custom_settings: Optional[Settings] = None) -> FastAPI:
    settings = custom_settings or get_settings()
    settings.temp_dir.mkdir(parents=True, exist_ok=True)
    db = Database(settings.db_path)

    async def retention_loop() -> None:
        while True:
            await asyncio.sleep(86400)
            try:
                db.purge_old_logs(settings.retention_days)
            except Exception:
                pass

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        db.purge_old_logs(settings.retention_days)
        task = asyncio.create_task(retention_loop())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="MAI-Transcribe Portal", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    if IMAGE_DIR.is_dir():
        app.mount("/image", StaticFiles(directory=str(IMAGE_DIR)), name="image")

    def require_user(request: Request) -> dict:
        token = request.cookies.get(USER_COOKIE)
        payload = verify_session_token(token, settings.secret_key)
        if not payload or payload.get("role") != "user":
            raise HTTPException(status_code=401, detail="請先登入")
        user = db.get_user_by_id(int(payload["uid"]))
        if not user or not user["is_active"]:
            raise HTTPException(status_code=401, detail="帳號不存在或已被停用")
        return user

    def require_admin(request: Request) -> str:
        token = request.cookies.get(ADMIN_COOKIE)
        payload = verify_session_token(token, settings.secret_key)
        if not payload or payload.get("role") != "admin":
            raise HTTPException(status_code=401, detail="管理員未登入")
        return str(payload["sub"])

    @app.get("/", response_class=HTMLResponse)
    async def user_index():
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/api/site-info")
    async def site_info():
        return {
            "footer_text": settings.footer_text,
            "remember_days": settings.remember_days,
        }

    @app.post("/api/login")
    async def user_login(body: LoginRequest, request: Request, response: Response):
        ip = extract_client_ip(request)
        ua = request.headers.get("user-agent", "")
        user = db.get_user_by_username(body.username)
        if not user or not verify_password(body.password, user["password_hash"]):
            db.log_login(
                username=body.username.strip(),
                ip_address=ip,
                user_agent=ua,
                success=False,
                user_id=user["id"] if user else None,
                reason="帳號或密碼錯誤",
            )
            raise HTTPException(status_code=401, detail="帳號或密碼錯誤")

        if not user["is_active"]:
            db.log_login(
                username=user["username"],
                ip_address=ip,
                user_agent=ua,
                success=False,
                user_id=user["id"],
                reason="帳號已停用",
            )
            raise HTTPException(status_code=403, detail="此帳號已被停用，請聯絡管理員")

        db.log_login(
            username=user["username"],
            ip_address=ip,
            user_agent=ua,
            success=True,
            user_id=user["id"],
            reason="登入成功",
        )
        ttl_hours = settings.remember_days * 24 if body.remember_me else settings.session_ttl_hours
        token = create_session_token(
            {"role": "user", "uid": user["id"], "sub": user["username"]},
            settings.secret_key,
            ttl_hours,
        )
        response.set_cookie(
            key=USER_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            max_age=(ttl_hours * 3600) if body.remember_me else None,
        )
        return {"ok": True, "username": user["username"], "display_name": user["display_name"]}

    @app.post("/api/logout")
    async def user_logout(response: Response):
        response.delete_cookie(USER_COOKIE)
        return {"ok": True}

    @app.get("/api/me")
    async def user_me(user: dict = Depends(require_user)):
        quota = db.get_user_quota_status(user["id"])
        return {
            "id": user["id"],
            "username": user["username"],
            "display_name": user["display_name"],
            "quota": quota,
            "export_formats": list(SUPPORTED_FORMATS.keys()),
        }

    @app.get("/api/history")
    async def user_history(user: dict = Depends(require_user)):
        rows = db.get_usage_logs(user_id=user["id"], limit=50, include_result=False, include_hidden=False)
        for r in rows:
            r.pop("model", None)
        return {"items": rows}

    @app.delete("/api/history")
    async def clear_user_history(user: dict = Depends(require_user)):
        cleared = db.clear_user_history(user["id"])
        return {"ok": True, "cleared": cleared}

    @app.post("/api/transcribe")
    async def transcribe_file(
        file: UploadFile = File(...),
        diarization: bool = Form(True),
        chinese_script: str = Form("traditional"),
        locales: str = Form(""),
        phrases: str = Form(""),
        user: dict = Depends(require_user),
    ):
        t0 = time.perf_counter()
        orig_name = Path(file.filename or "upload.bin").name
        suffix = Path(orig_name).suffix.lower() or ".bin"
        job_dir = settings.temp_dir / uuid.uuid4().hex
        job_dir.mkdir(parents=True, exist_ok=True)
        raw_path = job_dir / f"input{suffix}"
        audio_path = job_dir / "extracted.mp3"

        reserved_seconds = 0.0
        ym = current_year_month()
        audio_duration = 0.0
        file_type = "audio"

        try:
            max_bytes = settings.max_upload_mb * 1024 * 1024
            written = 0
            with raw_path.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    written += len(chunk)
                    if written > max_bytes:
                        raise HTTPException(
                            status_code=413,
                            detail=f"檔案大小超過上限 ({settings.max_upload_mb} MB)",
                        )
                    out.write(chunk)

            media_info = await probe_media(raw_path)
            audio_duration = media_info.duration_seconds
            file_type = "video" if media_info.has_video else "audio"

            ok, quota_info = db.reserve_quota(user["id"], audio_duration, ym)
            if not ok:
                quota_label = "總配額" if quota_info.get("quota_type") == "total" else "本月免費配額"
                raise HTTPException(
                    status_code=403,
                    detail=(
                        f"{quota_label}不足（剩餘 {quota_info['remaining_seconds']:.1f} 秒，"
                        f"本檔案需 {audio_duration:.1f} 秒）"
                    ),
                )
            reserved_seconds = audio_duration

            await extract_audio_mp3(raw_path, audio_path)

            locale_list = [x.strip() for x in locales.split(",") if x.strip()] if locales else None
            phrase_list = [x.strip() for x in phrases.replace("\n", ",").split(",") if x.strip()] if phrases else None

            result = await transcribe_with_mai(
                audio_path=audio_path,
                endpoint=settings.azure_speech_endpoint,
                subscription_key=settings.azure_speech_key,
                api_version=settings.azure_speech_api_version,
                model=settings.mai_model,
                diarization=diarization,
                locales=locale_list,
                phrases=phrase_list,
            )
            result = convert_chinese_script(result, chinese_script)

            processing_ms = int((time.perf_counter() - t0) * 1000)
            result_json = json.dumps(result, ensure_ascii=False)
            log_id = db.log_usage(
                user_id=user["id"],
                username=user["username"],
                filename=orig_name,
                file_type=file_type,
                audio_duration_seconds=audio_duration,
                processing_ms=processing_ms,
                model=settings.mai_model,
                status="success",
                result_json=result_json,
            )
            segments = [
                {
                    "index": s.index,
                    "speaker": s.speaker,
                    "start_ms": s.start_ms,
                    "end_ms": s.end_ms,
                    "text": s.text,
                }
                for s in extract_segments(result)
            ]
            return {
                "log_id": log_id,
                "filename": orig_name,
                "file_type": file_type,
                "audio_duration_seconds": round(audio_duration, 2),
                "processing_ms": processing_ms,
                "quota": db.get_user_quota_status(user["id"], ym),
                "segments": segments,
            }
        except HTTPException as exc:
            if reserved_seconds > 0:
                db.refund_quota(user["id"], reserved_seconds, ym)
            processing_ms = int((time.perf_counter() - t0) * 1000)
            db.log_usage(
                user_id=user["id"],
                username=user["username"],
                filename=orig_name,
                file_type=file_type,
                audio_duration_seconds=audio_duration,
                processing_ms=processing_ms,
                model=settings.mai_model,
                status="failed",
                error_message=str(exc.detail),
            )
            raise
        except Exception as exc:
            if reserved_seconds > 0:
                db.refund_quota(user["id"], reserved_seconds, ym)
            processing_ms = int((time.perf_counter() - t0) * 1000)
            db.log_usage(
                user_id=user["id"],
                username=user["username"],
                filename=orig_name,
                file_type=file_type,
                audio_duration_seconds=audio_duration,
                processing_ms=processing_ms,
                model=settings.mai_model,
                status="failed",
                error_message=str(exc),
            )
            raise HTTPException(status_code=502, detail="語音轉錄處理失敗，請稍後再試或聯絡管理員。")
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    @app.get("/api/export/{log_id}/{fmt}")
    async def export_transcription(
        log_id: int,
        fmt: str,
        include_speaker: bool = True,
        user: dict = Depends(require_user),
    ):
        row = db.get_usage_log_by_id(log_id)
        if not row or row["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="找不到轉錄紀錄")
        if row["status"] != "success" or not row["result_json"]:
            raise HTTPException(status_code=400, detail="此筆紀錄沒有可匯出的轉錄結果")

        result = json.loads(row["result_json"])
        base_name = Path(row["filename"]).stem or "transcript"
        try:
            content, mime, ext = render_export(result, fmt, title=base_name, include_speaker=include_speaker)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        encoded_name = quote(f"{base_name}.{ext}")
        return Response(
            content=content,
            media_type=mime,
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
        )

    @app.get("/api/export-zip/{log_id}")
    async def export_transcription_zip(
        log_id: int,
        formats: str = "txt,srt",
        include_speaker: bool = True,
        user: dict = Depends(require_user),
    ):
        row = db.get_usage_log_by_id(log_id)
        if not row or row["user_id"] != user["id"]:
            raise HTTPException(status_code=404, detail="找不到轉錄紀錄")
        if row["status"] != "success" or not row["result_json"]:
            raise HTTPException(status_code=400, detail="此筆紀錄沒有可匯出的轉錄結果")

        result = json.loads(row["result_json"])
        base_name = Path(row["filename"]).stem or "transcript"
        fmt_list = [f.strip() for f in formats.split(",") if f.strip()]
        try:
            zip_bytes = render_export_zip(result, fmt_list, title=base_name, include_speaker=include_speaker)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        encoded_name = quote(f"{base_name}_exports.zip")
        return Response(
            content=zip_bytes,
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
        )

    # ---------------- Dynamic Admin Router (Hidden from User UI) ----------------
    admin_prefix = f"/{settings.admin_path}"
    admin_router = APIRouter(prefix=admin_prefix)

    @admin_router.get("", response_class=HTMLResponse)
    @admin_router.get("/", response_class=HTMLResponse)
    async def admin_page():
        return FileResponse(STATIC_DIR / "admin.html")

    @admin_router.post("/api/login")
    async def admin_login(body: LoginRequest, response: Response):
        user_ok = hmac.compare_digest(body.username.strip(), settings.admin_username)
        pass_ok = hmac.compare_digest(body.password, settings.admin_password)
        if not (user_ok and pass_ok):
            raise HTTPException(status_code=401, detail="管理員帳號或密碼錯誤")

        token = create_session_token(
            {"role": "admin", "sub": settings.admin_username},
            settings.secret_key,
            settings.session_ttl_hours,
        )
        response.set_cookie(
            key=ADMIN_COOKIE,
            value=token,
            httponly=True,
            samesite="lax",
            path=admin_prefix,
            max_age=settings.session_ttl_hours * 3600,
        )
        return {"ok": True, "username": settings.admin_username}

    @admin_router.post("/api/logout")
    async def admin_logout(response: Response):
        response.delete_cookie(ADMIN_COOKIE, path=admin_prefix)
        return {"ok": True}

    @admin_router.get("/api/me")
    async def admin_me(admin_user: str = Depends(require_admin)):
        return {
            "username": admin_user,
            "retention_days": settings.retention_days,
            "model": settings.mai_model,
            "default_monthly_quota_minutes": settings.default_monthly_quota_minutes,
        }

    @admin_router.get("/api/users")
    async def admin_list_users(_: str = Depends(require_admin)):
        return {"users": db.list_users_with_usage()}

    @admin_router.post("/api/users")
    async def admin_create_user(body: CreateUserRequest, _: str = Depends(require_admin)):
        if db.get_user_by_username(body.username):
            raise HTTPException(status_code=409, detail="使用者帳號已存在")
        user = db.create_user(
            username=body.username,
            password=body.password,
            display_name=body.display_name,
            monthly_quota_seconds=body.monthly_quota_minutes * 60,
            quota_type=body.quota_type,
            is_active=body.is_active,
        )
        return {"user": {k: v for k, v in user.items() if k != "password_hash"}}

    @admin_router.patch("/api/users/{user_id}")
    async def admin_update_user(user_id: int, body: UpdateUserRequest, _: str = Depends(require_admin)):
        updated = db.update_user(
            user_id=user_id,
            display_name=body.display_name,
            password=body.password,
            monthly_quota_seconds=body.monthly_quota_minutes * 60 if body.monthly_quota_minutes is not None else None,
            quota_type=body.quota_type,
            is_active=body.is_active,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="找不到使用者")
        return {"user": {k: v for k, v in updated.items() if k != "password_hash"}}

    @admin_router.delete("/api/users/{user_id}")
    async def admin_delete_user(user_id: int, _: str = Depends(require_admin)):
        if not db.delete_user(user_id):
            raise HTTPException(status_code=404, detail="找不到使用者")
        return {"ok": True}

    @admin_router.get("/api/usage-logs")
    async def admin_usage_logs(
        username: Optional[str] = None,
        limit: int = 200,
        _: str = Depends(require_admin),
    ):
        return {"logs": db.get_usage_logs(username=username, limit=limit, include_result=False)}

    @admin_router.get("/api/login-logs")
    async def admin_login_logs(
        username: Optional[str] = None,
        limit: int = 200,
        _: str = Depends(require_admin),
    ):
        return {"logs": db.get_login_logs(username=username, limit=limit)}

    @admin_router.post("/api/cleanup")
    async def admin_cleanup(_: str = Depends(require_admin)):
        return db.purge_old_logs(settings.retention_days)

    app.include_router(admin_router)
    return app


app = create_app()
