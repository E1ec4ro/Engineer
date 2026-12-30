import os
from dotenv import load_dotenv

load_dotenv()


def _normalize_openai_base_url(url: str) -> str:
    if not url:
        return url
    normalized = url.strip().rstrip("/")
    while normalized.endswith("/chat/completions"):
        normalized = normalized[: -len("/chat/completions")].rstrip("/")
    return normalized.rstrip("/") + "/"


# --- КОНФИГУРАЦИЯ API ---
API_KEY = os.getenv("API_KEY", "")
BASE_URL = _normalize_openai_base_url(os.getenv("BASE_URL", "http://127.0.0.1:11434/v1"))
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/")
MODEL_PRIMARY = os.getenv("MODEL_PRIMARY", "qwen2.5vl:7b")
MODEL_CHECKER = os.getenv("MODEL_CHECKER", "qwen2.5:7b")
MODEL_FALLBACK = os.getenv("MODEL_FALLBACK", MODEL_CHECKER or MODEL_PRIMARY)
LLM_TIMEOUT_SECONDS = float(os.getenv("LLM_TIMEOUT_SECONDS", "300"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))

# --- ЗАЩИТА WEB API ---
BACKEND_API_KEY = os.getenv("BACKEND_API_KEY", "")
BACKEND_ALLOWED_KEYS = [
    key.strip()
    for key in os.getenv("BACKEND_ALLOWED_KEYS", BACKEND_API_KEY).split(",")
    if key.strip()
]
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(15 * 1024 * 1024)))
RATE_LIMIT_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_MINUTE", "20"))
RATE_LIMIT_PER_KEY_PER_MINUTE = int(os.getenv("RATE_LIMIT_PER_KEY_PER_MINUTE", "30"))
API_KEY_DAILY_QUOTA = int(os.getenv("API_KEY_DAILY_QUOTA", "500"))
MAX_PARALLEL_ANALYSES = int(os.getenv("MAX_PARALLEL_ANALYSES", "3"))
ANALYZE_CACHE_TTL_SECONDS = int(os.getenv("ANALYZE_CACHE_TTL_SECONDS", "3600"))
CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
PRODUCTION_CORS_ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("PRODUCTION_CORS_ALLOWED_ORIGINS", "").split(",")
    if origin.strip()
]
CORS_ALLOW_CREDENTIALS = os.getenv("CORS_ALLOW_CREDENTIALS", "false").lower() == "true"
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
IS_PRODUCTION = APP_ENV in {"prod", "production"}
EFFECTIVE_CORS_ALLOWED_ORIGINS = (
    PRODUCTION_CORS_ALLOWED_ORIGINS if IS_PRODUCTION else CORS_ALLOWED_ORIGINS
)
REDIS_URL = os.getenv("REDIS_URL", "")

# --- СТОИМОСТЬ НОРМО-ЧАСА ---
LABOR_COST_PER_HOUR = 1200  # руб/час

# --- ХРАНЕНИЕ ВЕРСИЙ ЧЕРТЕЖЕЙ ---
MAX_VERSIONS_PER_DRAWING = 10
STORAGE_RETENTION_DAYS = 30

# --- РОЛИ ПОЛЬЗОВАТЕЛЕЙ ---
ROLE_ADMIN = "ADMIN"
ROLE_TECHNOLOGIST = "TECHNOLOGIST"
CURRENT_USER_ROLE = os.getenv("USER_ROLE", ROLE_ADMIN).upper()

# --- ДИЗАЙН ---
COLOR_SIDEBAR = "#FFFFFF"
COLOR_BG = "#F3F4F6"
COLOR_CARD = "#FFFFFF"
COLOR_ACCENT = "#2563EB"
COLOR_TEXT = "#1F2937"
COLOR_BORDER = "#E5E7EB"

# --- СТАНДАРТНЫЕ ДИАМЕТРЫ ---
STANDARD_DIAMETERS = [
    5, 5.5, 6, 6.3, 6.5, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 24, 25, 26, 27, 28, 30, 
    32, 34, 36, 38, 40, 42, 45, 48, 50, 52, 53, 56, 60, 63, 65, 70, 75, 80, 85, 90, 95, 100, 105, 110, 115, 
    120, 125, 130, 140, 150, 160, 170, 180, 190, 200, 210, 220, 230, 240, 250, 260, 270
]
