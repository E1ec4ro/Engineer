"""
Веб-версия ENGINEER PRO: API + раздача статики.
Запуск: python web_server.py
или: uvicorn web_server:app --host 0.0.0.0 --port 8000
"""
import base64
import hashlib
import io
import json
import logging
import os
import sys
import tempfile
import threading
import time
import uuid
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import date, datetime, time as dt_time, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field

from config import (
    ANALYZE_CACHE_TTL_SECONDS,
    APP_ENV,
    API_KEY_DAILY_QUOTA,
    BACKEND_ALLOWED_KEYS,
    CORS_ALLOW_CREDENTIALS,
    EFFECTIVE_CORS_ALLOWED_ORIGINS,
    IS_PRODUCTION,
    MAX_PARALLEL_ANALYSES,
    MAX_UPLOAD_BYTES,
    RATE_LIMIT_PER_KEY_PER_MINUTE,
    RATE_LIMIT_PER_MINUTE,
    REDIS_URL,
)
from database import load_enterprise_settings_dict
from enterprise_settings import EnterpriseSettings
from utils import (
    build_economic_rows_from_report,
    extract_norming_data,
    save_to_excel,
    save_to_word,
)

def _resolve_frontend_dirs() -> tuple[Path, Path]:
    """
    Каталог со статикой для FastAPI.
    Сначала web_server_static/ рядом с этим файлом — так Vercel кладёт файлы в бандл функции.
    Каталог public/ на Vercel часто не попадает в ФС serverless, только на CDN.
    """
    root = Path(__file__).resolve().parent
    bundled = root / "web_server_static"
    if (bundled / "index.html").is_file() and (bundled / "static").is_dir():
        return bundled / "static", bundled / "index.html"
    public = root / "public"
    if (public / "index.html").is_file() and (public / "static").is_dir():
        return public / "static", public / "index.html"
    legacy = root / "web" / "static"
    if (legacy / "index.html").is_file():
        return legacy, legacy / "index.html"
    return bundled / "static", bundled / "index.html"


STATIC_DIR, INDEX_HTML = _resolve_frontend_dirs()

logger = logging.getLogger("smart_engineer.web")

ALLOWED_UPLOAD_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}
ALLOWED_UPLOAD_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/tiff",
}
Image.MAX_IMAGE_PIXELS = 25_000_000
_rate_limit_lock = threading.Lock()
_rate_limit_hits: dict[str, deque[float]] = defaultdict(deque)
_rate_limit_key_hits: dict[str, deque[float]] = defaultdict(deque)
_daily_quota_state: dict[str, tuple[str, int]] = {}
_analyze_semaphore = threading.BoundedSemaphore(value=max(1, MAX_PARALLEL_ANALYSES))
_cache_lock = threading.Lock()
_analyze_cache: dict[str, tuple[float, dict[str, Any]]] = {}

try:
    from redis import Redis
except Exception:
    Redis = None

_redis_client = None
if REDIS_URL and Redis is not None:
    try:
        _redis_client = Redis.from_url(REDIS_URL, decode_responses=True)
    except Exception:
        _redis_client = None

def _mask_sensitive(text: str) -> str:
    masked = text or ""
    for key in BACKEND_ALLOWED_KEYS:
        if key:
            masked = masked.replace(key, "***")
    return masked


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, datefmt="%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "message": _mask_sensitive(str(record.getMessage())),
            "request_id": getattr(record, "request_id", "-"),
        }
        return json.dumps(payload, ensure_ascii=False)


def _setup_json_logger() -> None:
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        logger.handlers.clear()
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(JsonLogFormatter())
    logger.addHandler(stream_handler)


_setup_json_logger()


class RequestLogAdapter(logging.LoggerAdapter):
    def process(self, msg, kwargs):
        extra = kwargs.setdefault("extra", {})
        extra.setdefault("request_id", self.extra.get("request_id", "-"))
        return msg, kwargs


def _validate_cors_config() -> None:
    origins = EFFECTIVE_CORS_ALLOWED_ORIGINS
    if any(origin.strip() == "*" for origin in origins):
        raise RuntimeError("CORS '*' запрещен. Укажите явный allowlist доменов.")
    if CORS_ALLOW_CREDENTIALS and any(origin.strip() == "*" for origin in origins):
        raise RuntimeError("CORS_ALLOW_CREDENTIALS=true нельзя использовать с '*' origin.")
    if IS_PRODUCTION:
        if not origins:
            raise RuntimeError(
                "В production нужно задать PRODUCTION_CORS_ALLOWED_ORIGINS (через запятую)."
            )
        for origin in origins:
            low = origin.lower()
            if "localhost" in low or "127.0.0.1" in low:
                raise RuntimeError(
                    f"В production запрещен локальный CORS origin: {origin}"
                )


def _startup_validate_security_config() -> None:
    _validate_cors_config()
    logger.info(f"Startup config validated (env={APP_ENV}, cors_origins={len(EFFECTIVE_CORS_ALLOWED_ORIGINS)})")


def _shutdown_release_resources() -> None:
    global _engine
    # Redis client cleanup for graceful shutdown (when runtime supports it).
    if _redis_client is not None:
        try:
            _redis_client.close()
        except Exception:
            pass
        try:
            _redis_client.connection_pool.disconnect()
        except Exception:
            pass
    # Drop lazy singleton reference to allow GC and cleaner restarts.
    _engine = None


@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    _startup_validate_security_config()
    yield
    _shutdown_release_resources()


app = FastAPI(title="SMART ENGINEER Web", lifespan=app_lifespan)
if EFFECTIVE_CORS_ALLOWED_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=EFFECTIVE_CORS_ALLOWED_ORIGINS,
        allow_credentials=CORS_ALLOW_CREDENTIALS,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "X-Request-ID"],
    )


def _merge_enterprise_settings_from_json(client_json: Optional[str]) -> EnterpriseSettings:
    base = load_enterprise_settings_dict()
    if client_json:
        try:
            client = json.loads(client_json)
            if isinstance(client, dict):
                for k, v in client.items():
                    if v is not None and str(v).strip() != "":
                        base[k] = v
        except json.JSONDecodeError:
            pass
    return EnterpriseSettings.from_dict(base)


def _merge_enterprise_settings_from_dict(data: Optional[Dict[str, Any]]) -> EnterpriseSettings:
    base = load_enterprise_settings_dict()
    if data:
        for k, v in data.items():
            if v is not None and str(v).strip() != "":
                base[k] = v
    return EnterpriseSettings.from_dict(base)


def _is_protected_path(path: str) -> bool:
    return path == "/api/analyze" or path.startswith("/api/export/")


def _retry_after_to_next_minute() -> int:
    now = int(time.time())
    return max(1, 60 - (now % 60))


def _check_rate_limit_local(bucket: deque[float], limit: int) -> tuple[bool, int]:
    now = time.time()
    window_start = now - 60
    while bucket and bucket[0] < window_start:
        bucket.popleft()
    if len(bucket) >= limit:
        retry_after = max(1, int(60 - (now - bucket[0])))
        return False, retry_after
    bucket.append(now)
    return True, 0


def _redis_incr_with_ttl(key: str, ttl_seconds: int) -> Optional[int]:
    if _redis_client is None:
        return None
    try:
        raw_val = _redis_client.incr(key)
        current = int(raw_val)
        if current == 1:
            _redis_client.expire(key, ttl_seconds)
        return current
    except Exception:
        return None


def _check_rate_limit_redis(scope: str, identifier: str, limit: int) -> Optional[tuple[bool, int]]:
    now = int(time.time())
    minute_bucket = now // 60
    key_hash = hashlib.sha256(identifier.encode("utf-8")).hexdigest()[:16]
    redis_key = f"ratelimit:{scope}:{key_hash}:{minute_bucket}"
    current = _redis_incr_with_ttl(redis_key, ttl_seconds=61)
    if current is None:
        return None
    if current > limit:
        return False, _retry_after_to_next_minute()
    return True, 0


def _check_rate_limit_ip(client_ip: str) -> tuple[bool, int]:
    redis_result = _check_rate_limit_redis("ip", client_ip, RATE_LIMIT_PER_MINUTE)
    if redis_result is not None:
        return redis_result
    with _rate_limit_lock:
        return _check_rate_limit_local(_rate_limit_hits[client_ip], RATE_LIMIT_PER_MINUTE)


def _check_rate_limit_by_key(api_key: str) -> tuple[bool, int]:
    redis_result = _check_rate_limit_redis("key", api_key, RATE_LIMIT_PER_KEY_PER_MINUTE)
    if redis_result is not None:
        return redis_result
    with _rate_limit_lock:
        return _check_rate_limit_local(_rate_limit_key_hits[api_key], RATE_LIMIT_PER_KEY_PER_MINUTE)


def _consume_daily_quota_local(api_key: str) -> bool:
    today = date.today().isoformat()
    day_key, current_count = _daily_quota_state.get(api_key, (today, 0))
    if day_key != today:
        day_key, current_count = today, 0
    if current_count >= API_KEY_DAILY_QUOTA:
        _daily_quota_state[api_key] = (day_key, current_count)
        return False
    _daily_quota_state[api_key] = (day_key, current_count + 1)
    return True


def _consume_daily_quota(api_key: str) -> bool:
    today = date.today()
    key_hash = hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:16]
    redis_key = f"quota:daily:{key_hash}:{today.isoformat()}"
    tomorrow = today + timedelta(days=1)
    next_midnight = datetime.combine(tomorrow, dt_time.min)
    ttl = max(60, int((next_midnight - datetime.now()).total_seconds()) + 60)
    current = _redis_incr_with_ttl(redis_key, ttl_seconds=ttl)
    if current is not None:
        return current <= API_KEY_DAILY_QUOTA
    with _rate_limit_lock:
        return _consume_daily_quota_local(api_key)


def _validate_upload(request: Request, file: UploadFile, raw: bytes) -> None:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > MAX_UPLOAD_BYTES:
                raise HTTPException(413, f"Файл слишком большой. Максимум: {MAX_UPLOAD_BYTES} байт")
        except ValueError:
            pass
    ext = Path((file.filename or "").lower()).suffix
    if ext not in ALLOWED_UPLOAD_EXTENSIONS:
        raise HTTPException(400, "Недопустимый тип файла")
    if file.content_type and file.content_type.lower() not in ALLOWED_UPLOAD_MIME_TYPES:
        raise HTTPException(400, "Недопустимый MIME-тип файла")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"Файл слишком большой. Максимум: {MAX_UPLOAD_BYTES} байт")


def _cache_key_for_payload(raw: bytes, enterprise_settings: Optional[str]) -> str:
    payload = raw + b"|" + (enterprise_settings or "").encode("utf-8")
    return "analyze:" + hashlib.sha256(payload).hexdigest()


def _cache_get(cache_key: str) -> Optional[dict[str, Any]]:
    if _redis_client is not None:
        try:
            payload = _redis_client.get(cache_key)
            if payload:
                cached = json.loads(payload)
                if isinstance(cached, dict):
                    return cached
        except Exception:
            pass
    with _cache_lock:
        item = _analyze_cache.get(cache_key)
        if not item:
            return None
        expires_at, payload = item
        if expires_at <= time.time():
            _analyze_cache.pop(cache_key, None)
            return None
        return payload


def _cache_set(cache_key: str, payload: dict[str, Any]) -> None:
    if _redis_client is not None:
        try:
            _redis_client.setex(cache_key, ANALYZE_CACHE_TTL_SECONDS, json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass
    with _cache_lock:
        _analyze_cache[cache_key] = (time.time() + ANALYZE_CACHE_TTL_SECONDS, payload)


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    request.state.request_id = request_id

    if _is_protected_path(request.url.path):
        if not BACKEND_ALLOWED_KEYS:
            return JSONResponse(
                status_code=500,
                content={
                    "ok": False,
                    "error_code": "SECURITY_NOT_CONFIGURED",
                    "detail": "BACKEND_ALLOWED_KEYS is not configured",
                },
                headers={"X-Request-ID": request_id},
            )
        client_ip = request.client.host if request.client else "unknown"
        provided_key = request.headers.get("x-api-key") or ""
        if provided_key not in BACKEND_ALLOWED_KEYS:
            return JSONResponse(
                status_code=401,
                content={"ok": False, "error_code": "UNAUTHORIZED", "detail": "Invalid API key"},
                headers={"X-Request-ID": request_id},
            )
        ok_ip, retry_after_ip = _check_rate_limit_ip(client_ip)
        ok_key, retry_after_key = _check_rate_limit_by_key(provided_key)
        if not ok_ip:
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error_code": "RATE_LIMITED", "detail": "Too many requests"},
                headers={"Retry-After": str(retry_after_ip), "X-Request-ID": request_id},
            )
        if not ok_key:
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error_code": "RATE_LIMITED_KEY", "detail": "Too many requests for key"},
                headers={"Retry-After": str(retry_after_key), "X-Request-ID": request_id},
            )
        if request.url.path == "/api/analyze" and not _consume_daily_quota(provided_key):
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error_code": "QUOTA_EXCEEDED", "detail": "Daily quota exceeded"},
                headers={"X-Request-ID": request_id},
            )

    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    request_id = getattr(request.state, "request_id", "-")
    req_logger = RequestLogAdapter(logger, {"request_id": request_id})
    req_logger.exception("Unhandled server error")
    return JSONResponse(
        status_code=500,
        content={"ok": False, "error_code": "INTERNAL_ERROR", "detail": "Internal server error"},
        headers={"X-Request-ID": request_id},
    )
_engine: Optional[Any] = None


def get_engine() -> Any:
    """Ленивый импорт AIEngine — ускоряет cold start на Vercel (главная без ИИ)."""
    global _engine
    if _engine is None:
        from ai_engine import AIEngine

        _engine = AIEngine()
    return _engine


def load_image_from_bytes(filename: str, data: bytes) -> Image.Image:
    name = (filename or "").lower()
    if name.endswith(".pdf"):
        import fitz  # только для PDF; PyMuPDF не грузим на cold start главной

        doc = fitz.open(stream=data, filetype="pdf")
        page = doc.load_page(0)
        pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5))
        img = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        doc.close()
        return img
    return Image.open(io.BytesIO(data)).convert("RGB")


def preview_png_base64(image: Image.Image, max_side: int = 960) -> str:
    prev = image.copy()
    prev.thumbnail((max_side, max_side))
    buf = io.BytesIO()
    prev.save(buf, format="PNG", optimize=True)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


class WordExportBody(BaseModel):
    title: str = Field(..., min_length=1, max_length=200)
    content: str = Field(..., min_length=1)
    image_base64: Optional[str] = None


class ExcelExportBody(BaseModel):
    """Либо готовые строки, либо полный текст отчёта для авторазбора (как в десктопе)."""
    rows: Optional[List[Dict[str, Any]]] = None
    content: Optional[str] = None


class NormExportBody(BaseModel):
    content: str = Field(..., min_length=1)
    enterprise_settings: Optional[Dict[str, Any]] = None


@app.post("/api/preview")
async def api_preview(request: Request, file: UploadFile = File(...)) -> JSONResponse:
    """Первая страница PDF / растр в PNG для браузера (без вызова ИИ)."""
    if not file.filename:
        raise HTTPException(400, "Имя файла не указано")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Пустой файл")
    _validate_upload(request, file, raw)
    try:
        image = await run_in_threadpool(load_image_from_bytes, file.filename, raw)
        preview_b64 = await run_in_threadpool(preview_png_base64, image)
    except Exception as e:
        raise HTTPException(400, "Не удалось открыть файл") from e
    return JSONResponse(
        {
            "ok": True,
            "filename": file.filename,
            "preview_png_base64": preview_b64,
        }
    )


@app.post("/api/analyze")
async def api_analyze(
    request: Request,
    file: UploadFile = File(...),
    enterprise_settings: Optional[str] = Form(None),
) -> JSONResponse:
    if not file.filename:
        raise HTTPException(400, "Имя файла не указано")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Пустой файл")
    _validate_upload(request, file, raw)
    cache_key = _cache_key_for_payload(raw, enterprise_settings)
    cached = _cache_get(cache_key)
    if cached:
        cached_response = dict(cached)
        cached_response["filename"] = file.filename
        cached_response["cached"] = True
        return JSONResponse(cached_response)
    try:
        image = await run_in_threadpool(load_image_from_bytes, file.filename, raw)
    except Exception as e:
        raise HTTPException(400, "Не удалось открыть файл") from e

    acquired = False
    try:
        acquired = _analyze_semaphore.acquire(timeout=5)
        if not acquired:
            return JSONResponse(
                status_code=429,
                content={"ok": False, "error_code": "ANALYZE_BUSY", "error": "Сервис перегружен, повторите позже"},
            )
        from pipeline import run_drawing_analysis

        settings = _merge_enterprise_settings_from_json(enterprise_settings)
        out = await run_in_threadpool(run_drawing_analysis, get_engine(), image, settings)
    except Exception as e:
        request_id = getattr(request.state, "request_id", "-")
        req_logger = RequestLogAdapter(logger, {"request_id": request_id})
        req_logger.exception("Analyze request failed")
        error_text = str(e) or "UNKNOWN_ERROR"
        if "LLM_AUTH_FAILED" in error_text:
            error_code = "LLM_AUTH_FAILED"
        elif "LLM_BAD_REQUEST" in error_text:
            error_code = "LLM_BAD_REQUEST"
        elif "LLM_UNAVAILABLE" in error_text:
            error_code = "LLM_UNAVAILABLE"
        elif "timeout" in error_text.lower():
            error_code = "LLM_TIMEOUT"
        else:
            error_code = "ANALYZE_FAILED"
        return JSONResponse(
            status_code=502,
            content={
                "ok": False,
                "error_code": error_code,
                "error": "Ошибка анализа",
                "detail": error_text[:300],
                "filename": file.filename,
            },
        )
    finally:
        if acquired:
            _analyze_semaphore.release()

    validation = [{"text": t, "tag": tag} for t, tag in out["validation_messages"]]
    preview = await run_in_threadpool(preview_png_base64, image)

    payload = {
        "ok": True,
        "filename": file.filename,
        "preview_png_base64": preview,
        "api_usage": out.get("api_usage"),
        "final_clean": out["final_clean"],
        "result_plain": out["result_text"],
        "validation": validation,
        "body_lines": out["body_lines"],
        "tech": out["tech_text"],
        "otk": out["otk_text"],
        "glossary": out["glossary_text"],
        "economics": out.get("economics_text") or "",
        "enterprise_settings": out.get("enterprise_settings") or {},
        "cached": False,
    }
    _cache_set(cache_key, payload)
    return JSONResponse(payload)


@app.post("/api/export/word")
async def api_export_word(body: WordExportBody, background_tasks: BackgroundTasks):
    img = None
    if body.image_base64:
        try:
            b64 = body.image_base64.split(",")[-1].strip()
            img = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        except Exception as e:
            raise HTTPException(400, "Некорректное изображение") from e

    fd, path = tempfile.mkstemp(suffix=".docx")
    os.close(fd)
    try:
        save_to_word(body.content, img, body.title, path)
    except Exception as e:
        _safe_unlink(path)
        raise HTTPException(500, "Не удалось сформировать Word") from e

    background_tasks.add_task(_safe_unlink, path)
    return FileResponse(
        path,
        filename="export.docx",
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )


@app.post("/api/export/excel")
async def api_export_excel(body: ExcelExportBody, background_tasks: BackgroundTasks):
    rows: List[Dict[str, Any]] = []
    if body.rows:
        rows = body.rows
    elif body.content:
        rows = build_economic_rows_from_report(body.content)
    if not rows:
        raise HTTPException(400, "Нет данных для Excel (пустой расчёт или не передан content)")

    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        save_to_excel(rows, path)
    except Exception as e:
        _safe_unlink(path)
        raise HTTPException(500, "Не удалось сформировать Excel") from e

    background_tasks.add_task(_safe_unlink, path)
    return FileResponse(
        path,
        filename="calculation.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@app.post("/api/export/norms")
async def api_export_norms(body: NormExportBody, background_tasks: BackgroundTasks):
    settings = _merge_enterprise_settings_from_dict(body.enterprise_settings)
    norm_data = extract_norming_data(body.content, settings)
    if not norm_data:
        raise HTTPException(400, "Данные по нормированию не найдены")

    fd, path = tempfile.mkstemp(suffix=".xlsx")
    os.close(fd)
    try:
        save_to_excel(norm_data, path)
    except Exception as e:
        _safe_unlink(path)
        raise HTTPException(500, "Не удалось сформировать Excel") from e

    background_tasks.add_task(_safe_unlink, path)
    return FileResponse(
        path,
        filename="norming.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# На Vercel запросы к / часто идут в эту же функцию (а не только в CDN public/), поэтому отдаём HTML и static всегда.
if STATIC_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
async def index_page():
    if not INDEX_HTML.is_file():
        return JSONResponse(
            {
                "detail": "Статика не найдена. Нужны web_server_static/index.html и web_server_static/static/ "
                "(или public/, или web/static/)."
            },
            status_code=404,
        )
    return FileResponse(INDEX_HTML)


@app.get("/api/health")
async def api_health():
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("web_server:app", host="127.0.0.1", port=8000, reload=False)
