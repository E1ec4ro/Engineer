import os
import json
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from config import MAX_VERSIONS_PER_DRAWING, STORAGE_RETENTION_DAYS

# --- ХРАНЕНИЕ ВЕРСИЙ ЧЕРТЕЖЕЙ ---

PROJECT_ROOT = Path(__file__).resolve().parent
STORAGE_DIR = PROJECT_ROOT / "storage"
VERSION_STORAGE_DIR = STORAGE_DIR / "versions"
DRAWING_HISTORY_DB = STORAGE_DIR / "drawing_history.sqlite3"


def _connect_history_db():
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    VERSION_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    return sqlite3.connect(DRAWING_HISTORY_DB)


def init_drawing_history_db() -> None:
    """Создаёт таблицу истории версий чертежей, если её ещё нет."""
    with _connect_history_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS drawing_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                version_number INTEGER NOT NULL,
                upload_date TEXT NOT NULL,
                user_name TEXT,
                comment TEXT,
                file_path TEXT NOT NULL,
                analysis_date TEXT,
                final_clean TEXT,
                result_text TEXT,
                tech_text TEXT,
                otk_text TEXT,
                glossary_text TEXT,
                economics_text TEXT,
                api_usage_json TEXT,
                nuances TEXT,
                tags_json TEXT
            )
            """
        )
        existing_columns = {
            row[1]
            for row in conn.execute("PRAGMA table_info(drawing_history)").fetchall()
        }
        migrations = {
            "analysis_date": "TEXT",
            "final_clean": "TEXT",
            "result_text": "TEXT",
            "tech_text": "TEXT",
            "otk_text": "TEXT",
            "glossary_text": "TEXT",
            "economics_text": "TEXT",
            "api_usage_json": "TEXT",
            "nuances": "TEXT",
            "tags_json": "TEXT",
        }
        for column, column_type in migrations.items():
            if column not in existing_columns:
                conn.execute(f"ALTER TABLE drawing_history ADD COLUMN {column} {column_type}")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS detail_nuance_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                drawing_id INTEGER NOT NULL,
                changed_at TEXT NOT NULL,
                user_name TEXT,
                old_nuances TEXT,
                new_nuances TEXT,
                old_tags_json TEXT,
                new_tags_json TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_drawing_history_filename_date "
            "ON drawing_history(filename, upload_date DESC)"
        )


# --- ПАРАМЕТРЫ ПРЕДПРИЯТИЯ (пользовательские значения) ---

ENTERPRISE_SETTINGS_KEY = "enterprise_settings"


def init_app_kv_db() -> None:
    """Ключ-значение в той же SQLite, что и история чертежей."""
    with _connect_history_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS app_kv (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )


def load_enterprise_settings_dict() -> dict:
    init_drawing_history_db()
    init_app_kv_db()
    with _connect_history_db() as conn:
        row = conn.execute(
            "SELECT value FROM app_kv WHERE key = ?",
            (ENTERPRISE_SETTINGS_KEY,),
        ).fetchone()
    if not row or not row[0]:
        return {}
    try:
        data = json.loads(row[0])
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_enterprise_settings_dict(data: dict) -> None:
    init_drawing_history_db()
    init_app_kv_db()
    payload = json.dumps(data, ensure_ascii=False)
    with _connect_history_db() as conn:
        conn.execute(
            """
            INSERT INTO app_kv (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (ENTERPRISE_SETTINGS_KEY, payload),
        )


def drawing_has_versions(filename: str) -> bool:
    init_drawing_history_db()
    with _connect_history_db() as conn:
        row = conn.execute(
            "SELECT 1 FROM drawing_history WHERE filename = ? LIMIT 1",
            (filename,),
        ).fetchone()
    return row is not None


def next_drawing_version(filename: str) -> int:
    init_drawing_history_db()
    with _connect_history_db() as conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(version_number), 0) + 1 FROM drawing_history WHERE filename = ?",
            (filename,),
        ).fetchone()
    return int(row[0] if row else 1)


def _version_file_path(filename: str, version_number: int) -> Path:
    base = Path(filename).stem
    ext = Path(filename).suffix
    safe_base = "".join(ch if ch.isalnum() or ch in (" ", ".", "_", "-") else "_" for ch in base).strip()
    safe_base = safe_base or "drawing"
    return VERSION_STORAGE_DIR / f"{safe_base}_v{version_number}{ext}"


def add_drawing_version(source_path: str, user_name: str = "", comment: str = "") -> dict:
    """
    Копирует файл в storage/versions и записывает версию в drawing_history.
    Возвращает запись новой версии.
    """
    init_drawing_history_db()
    source = Path(source_path)
    filename = source.name
    version_number = next_drawing_version(filename)
    target = _version_file_path(filename, version_number)
    VERSION_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, target)

    upload_date = datetime.now().isoformat(timespec="seconds")
    with _connect_history_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO drawing_history (filename, version_number, upload_date, user_name, comment, file_path)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (filename, version_number, upload_date, user_name, comment, str(target)),
        )
        version_id = int(cur.lastrowid)
    cleanup_old_drawing_versions(filename)
    return get_drawing_history_record(version_id)


def get_drawing_history_record(record_id: int) -> dict:
    init_drawing_history_db()
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, filename, version_number, upload_date, user_name, comment, file_path, "
            "analysis_date, final_clean, result_text, tech_text, otk_text, glossary_text, "
            "economics_text, api_usage_json, nuances, tags_json "
            "FROM drawing_history WHERE id = ?",
            (record_id,),
        ).fetchone()
    return dict(row) if row else {}


def list_drawing_history(filename: str | None = None) -> list[dict]:
    init_drawing_history_db()
    query = (
        "SELECT id, filename, version_number, upload_date, user_name, comment, file_path, "
        "analysis_date, final_clean, result_text, tech_text, otk_text, glossary_text, "
        "economics_text, api_usage_json, nuances, tags_json "
        "FROM drawing_history"
    )
    params = ()
    if filename:
        query += " WHERE filename = ?"
        params = (filename,)
    query += " ORDER BY datetime(upload_date) DESC, id DESC"
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, params).fetchall()
    return [dict(row) for row in rows]


def save_drawing_analysis(record_id: int, analysis: dict) -> dict:
    """Сохраняет результат ИИ-анализа для конкретной версии чертежа."""
    init_drawing_history_db()
    analysis_date = datetime.now().isoformat(timespec="seconds")
    api_usage = analysis.get("api_usage") or {}
    with _connect_history_db() as conn:
        conn.execute(
            """
            UPDATE drawing_history
            SET analysis_date = ?,
                final_clean = ?,
                result_text = ?,
                tech_text = ?,
                otk_text = ?,
                glossary_text = ?,
                economics_text = ?,
                api_usage_json = ?
            WHERE id = ?
            """,
            (
                analysis_date,
                analysis.get("final_clean", ""),
                analysis.get("result_text", ""),
                analysis.get("tech_text", ""),
                analysis.get("otk_text", ""),
                analysis.get("glossary_text", ""),
                analysis.get("economics_text", ""),
                json.dumps(api_usage, ensure_ascii=False),
                record_id,
            ),
        )
    return get_drawing_history_record(record_id)


PRESET_ENGINEERING_NUANCES = [
    {"tag": "тонкостенная", "text": "Тонкостенная деталь: высокий риск деформации при зажиме, нужен мягкий или распределенный прижим."},
    {"tag": "глубокое отверстие", "text": "Глубокое отверстие: контролировать увод сверла, применять ступенчатое сверление и подачу СОЖ в зону резания."},
    {"tag": "труднообрабатываемый материал", "text": "Труднообрабатываемый материал: снижать скорость резания, контролировать нагрев и стойкость инструмента."},
    {"tag": "нержавеющая сталь", "text": "Нержавеющая сталь: склонна к наклепу, нельзя допускать трения без резания и тупого инструмента."},
    {"tag": "титан", "text": "Титан: низкая теплопроводность, нужен острый инструмент, стабильная подача и эффективное охлаждение."},
    {"tag": "жаропрочный сплав", "text": "Жаропрочный сплав: возможен быстрый износ режущей кромки, требуется контроль стойкости и жесткости системы."},
    {"tag": "алюминиевое литье", "text": "Алюминиевое литье: учитывать пористость, припуски и риск выкрашивания кромок."},
    {"tag": "тонкостенное литье", "text": "Тонкостенное литье: возможны скрытые раковины и коробление после снятия припуска."},
    {"tag": "пористость", "text": "Пористость заготовки: критичные поверхности проверять после черновой обработки."},
    {"tag": "коробление", "text": "Коробление: делать симметричное снятие припуска и промежуточный контроль баз."},
    {"tag": "остаточные напряжения", "text": "Остаточные напряжения: предусмотреть стабилизацию или вылеживание после черновой обработки."},
    {"tag": "длинномерная деталь", "text": "Длинномерная деталь: контролировать прогиб, использовать люнеты или дополнительные опоры."},
    {"tag": "малый диаметр", "text": "Малый диаметр: риск поломки инструмента, нужен контроль биения и аккуратный вывод стружки."},
    {"tag": "большой вылет инструмента", "text": "Большой вылет инструмента: снижать режимы, контролировать вибрации и чистоту поверхности."},
    {"tag": "вибрации", "text": "Вибрации: проверить жесткость крепления, вылет, радиус пластины и режимы резания."},
    {"tag": "тонкая перемычка", "text": "Тонкая перемычка: оставлять технологические ребра или менять порядок обработки."},
    {"tag": "глухое отверстие", "text": "Глухое отверстие: контролировать глубину, дно отверстия и отвод стружки."},
    {"tag": "пересекающиеся отверстия", "text": "Пересекающиеся отверстия: возможен увод инструмента и заусенцы в зоне пересечения."},
    {"tag": "соосность", "text": "Соосность: обработку связанных диаметров желательно выполнять за один установ."},
    {"tag": "биение", "text": "Биение: проверять базы и последовательность чистовых операций."},
    {"tag": "параллельность", "text": "Параллельность: важны чистые технологические базы и контроль после переустановки."},
    {"tag": "перпендикулярность", "text": "Перпендикулярность: контролировать базирование и состояние упорных поверхностей."},
    {"tag": "точная посадка", "text": "Точная посадка: оставить припуск на чистовую операцию и контролировать температуру детали."},
    {"tag": "IT6", "text": "Квалитет IT6: требуется стабильный финишный проход и измерение калиброванным инструментом."},
    {"tag": "шероховатость Ra0.8", "text": "Ra 0.8 и ниже: подбирать финишный инструмент, радиус вершины и стабильную подачу."},
    {"tag": "шлифование", "text": "Шлифование: учитывать прижоги, правку круга и припуск после термообработки."},
    {"tag": "термообработка", "text": "Термообработка: предусмотреть деформации и припуск на последующую чистовую обработку."},
    {"tag": "закаленная сталь", "text": "Закаленная сталь: нужен инструмент по твердости, возможна замена точения на шлифование."},
    {"tag": "резьба", "text": "Резьба: контролировать фаску захода, калибр и риск срыва витка."},
    {"tag": "мелкая резьба", "text": "Мелкая резьба: особенно важен точный профиль инструмента и контроль заусенцев."},
    {"tag": "внутренняя канавка", "text": "Внутренняя канавка: ограниченный контроль размера, нужен подходящий измерительный инструмент."},
    {"tag": "узкая канавка", "text": "Узкая канавка: риск вибрации и поломки пластины, снижать подачу на входе."},
    {"tag": "острые кромки", "text": "Острые кромки: заранее задать снятие заусенцев и контроль безопасности кромок."},
    {"tag": "заусенцы", "text": "Заусенцы: предусмотреть отдельную операцию удаления, особенно после сверления и фрезерования."},
    {"tag": "сложное базирование", "text": "Сложное базирование: разработать схему установов и контроль повторяемости."},
    {"tag": "много установов", "text": "Много установов: риск накопления погрешности, критичные элементы обрабатывать совместно."},
    {"tag": "сварная заготовка", "text": "Сварная заготовка: учитывать поводку, припуски и снятие напряжений."},
    {"tag": "литая заготовка", "text": "Литая заготовка: проверить припуски, уклоны, корку и возможные включения."},
    {"tag": "поковка", "text": "Поковка: учитывать окалину, неоднородность припуска и направление волокна."},
    {"tag": "нежесткая заготовка", "text": "Нежесткая заготовка: применять поддерживающую оснастку и минимизировать силы резания."},
    {"tag": "тонкое ребро", "text": "Тонкое ребро: обрабатывать с поддержкой и не перегревать локально."},
    {"tag": "глубокий карман", "text": "Глубокий карман: контролировать вылет фрезы, стружкоотвод и вибрации в углах."},
    {"tag": "малый радиус", "text": "Малый внутренний радиус: проверить доступность инструмента и остаточный материал в углах."},
    {"tag": "закрытая зона", "text": "Закрытая зона обработки: проверить доступ инструмента и измерительного средства."},
    {"tag": "требуется спецоснастка", "text": "Спецоснастка: заранее оценить срок изготовления и повторяемость установки."},
    {"tag": "дорогой материал", "text": "Дорогой материал: минимизировать пробные проходы и контролировать риск брака на ранних этапах."},
    {"tag": "дефицитный инструмент", "text": "Дефицитный инструмент: проверить наличие до запуска и указать замену."},
    {"tag": "контроль ОТК", "text": "Критичный контроль ОТК: заранее определить метод измерения и контрольные точки."},
    {"tag": "трудный замер", "text": "Трудный замер: подготовить калибр, 3D-контроль или специальную измерительную схему."},
    {"tag": "риск брака", "text": "Риск брака: выделить критичную операцию и поставить промежуточный контроль."},
]


def get_preset_nuance_tags() -> list[dict]:
    return PRESET_ENGINEERING_NUANCES


def _parse_tags(tags) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        try:
            loaded = json.loads(tags)
            if isinstance(loaded, list):
                return [str(x).strip() for x in loaded if str(x).strip()]
        except json.JSONDecodeError:
            return [x.strip() for x in tags.split(",") if x.strip()]
    if isinstance(tags, list):
        return [str(x).strip() for x in tags if str(x).strip()]
    return []


def save_drawing_nuances(record_id: int, nuances: str, tags: list[str], user_name: str = "") -> dict:
    init_drawing_history_db()
    new_tags_json = json.dumps(_parse_tags(tags), ensure_ascii=False)
    nuances = str(nuances or "").strip()
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        old_row = conn.execute(
            "SELECT nuances, tags_json FROM drawing_history WHERE id = ?",
            (record_id,),
        ).fetchone()
        conn.execute(
            "UPDATE drawing_history SET nuances = ?, tags_json = ? WHERE id = ?",
            (nuances, new_tags_json, record_id),
        )
        conn.execute(
            """
            INSERT INTO detail_nuance_history
                (drawing_id, changed_at, user_name, old_nuances, new_nuances, old_tags_json, new_tags_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                record_id,
                _now_iso(),
                user_name,
                old_row["nuances"] if old_row else "",
                nuances,
                old_row["tags_json"] if old_row else "[]",
                new_tags_json,
            ),
        )
    return get_drawing_history_record(record_id)


def list_nuance_history(record_id: int) -> list[dict]:
    init_drawing_history_db()
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, drawing_id, changed_at, user_name, old_nuances, new_nuances, old_tags_json, new_tags_json "
            "FROM detail_nuance_history WHERE drawing_id = ? ORDER BY datetime(changed_at) DESC, id DESC",
            (record_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def check_similar_nuances(filename: str, tags: list[str] | None = None, exclude_id: int | None = None) -> list[dict]:
    init_drawing_history_db()
    stem = Path(filename or "").stem.lower()
    name_tokens = {token for token in stem.replace("_", " ").replace("-", " ").split() if len(token) >= 4}
    current_tags = set(_parse_tags(tags))
    matches = []
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT id, filename, version_number, nuances, tags_json FROM drawing_history "
            "WHERE COALESCE(nuances, '') <> '' ORDER BY datetime(upload_date) DESC, id DESC"
        ).fetchall()
    for row in rows:
        if exclude_id and row["id"] == exclude_id:
            continue
        row_tags = set(_parse_tags(row["tags_json"]))
        other_stem = Path(row["filename"] or "").stem.lower()
        name_match = bool(name_tokens and any(token in other_stem for token in name_tokens))
        tag_match = bool(current_tags and row_tags and current_tags.intersection(row_tags))
        if name_match or tag_match:
            matches.append(
                {
                    "id": row["id"],
                    "filename": row["filename"],
                    "version_number": row["version_number"],
                    "nuances": row["nuances"],
                    "tags": sorted(row_tags),
                    "match_type": "теги" if tag_match else "название",
                }
            )
    return matches[:5]


def cleanup_old_drawing_versions(filename: str | None = None) -> None:
    """Удаляет физические файлы и записи сверх лимита версий и старше срока хранения."""
    init_drawing_history_db()
    cutoff = datetime.now() - timedelta(days=STORAGE_RETENTION_DAYS)
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        params = (filename,) if filename else ()
        where = "WHERE filename = ?" if filename else ""
        rows = conn.execute(
            f"SELECT id, filename, file_path, upload_date FROM drawing_history {where} "
            "ORDER BY filename, datetime(upload_date) DESC, id DESC",
            params,
        ).fetchall()

        keep_count_by_name = {}
        delete_ids = []
        delete_paths = []
        for row in rows:
            name = row["filename"]
            keep_count_by_name[name] = keep_count_by_name.get(name, 0) + 1
            too_many = keep_count_by_name[name] > MAX_VERSIONS_PER_DRAWING
            try:
                too_old = datetime.fromisoformat(row["upload_date"]) < cutoff
            except ValueError:
                too_old = False
            if too_many or too_old:
                delete_ids.append(row["id"])
                delete_paths.append(row["file_path"])

        if delete_ids:
            placeholders = ",".join("?" for _ in delete_ids)
            conn.execute(f"DELETE FROM drawing_history WHERE id IN ({placeholders})", delete_ids)

    for path in delete_paths:
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass


# --- КОНСТАНТЫ И СПРАВОЧНИКИ ---

STANDARD_STEELS = {
    "Ст3": "ГОСТ 380-2005. Механические свойства: σв=370-480 МПа, δ5=26%. Хим. состав: C (0.14-0.22%), Mn (0.4-0.65%), Si (0.15-0.3%).",
    "45": "ГОСТ 1050-2013. Механические свойства: σв=600 МПа, σт=355 МПа, δ5=16%. Хим. состав: C (0.42-0.5%), Mn (0.5-0.8%), Si (0.17-0.37%).",
    "40Х": "ГОСТ 4543-2016. Механические свойства: σв=980 МПа, σт=785 МПа, δ5=10%. Хим. состав: C (0.37-0.45%), Cr (0.8-1.1%), Mn (0.5-0.8%).",
    "12Х18Н10Т": "ГОСТ 5632-2014. Механические свойства: σв=510 МПа, σт=196 МПа, δ5=40%. Хим. состав: C (<0.12%), Cr (17-19%), Ni (9-11%), Ti (0.4-0.7%)."
}

GOST_MATERIAL_DATABASE = {
    "Конструкционные": {
        "Ст3": "ГОСТ 380-2005. Аналоги: Ст3сп, Ст3пс.",
        "20": "ГОСТ 1050-2013. Аналоги: 15, 25.",
        "45": "ГОСТ 1050-2013. Аналоги: 40, 50, 40Х.",
        "40Х": "ГОСТ 4543-2016. Аналоги: 40ХН, 38ХГН."
    },
    "Инструментальные": {
        "У8А": "ГОСТ 1435-99. Аналоги: У7А, У9А.",
        "ХВГ": "ГОСТ 5950-2000. Аналоги: 9ХС, ХГС.",
        "Р6М5": "ГОСТ 19265-73. Аналоги: Р6М5К5, Р18."
    },
    "Нержавеющие": {
        "12Х18Н10Т": "ГОСТ 5632-2014. Аналоги: 08Х18Н10Т, AISI 321.",
        "20Х13": "ГОСТ 5632-2014. Аналоги: 12Х13, 30Х13.",
        "08Х18Н10": "ГОСТ 5632-2014. Аналоги: AISI 304."
    },
    "Жаропрочные": {
        "ХН77ТЮР": "ГОСТ 5632-2014. Аналоги: ЭИ437Б.",
        "10Х11Н23Т3МР": "ГОСТ 5632-2014. Аналоги: ЭП33."
    },
    "Цветные": {
        "Д16Т": "ГОСТ 4784-2019. Алюминиевый сплав. Аналоги: 2024 T3.",
        "БрАЖ9-4": "ГОСТ 18175-72. Бронза безоловянная. Аналоги: C61400.",
        "ЛС59-1": "ГОСТ 15527-2004. Латунь свинцовистая. Аналоги: C36000."
    }
}

GLOSSARY_DB = {
    "Ra": "Шероховатость поверхности (среднее арифметическое отклонение профиля). Влияет на трение и износ.",
    "Rz": "Шероховатость поверхности (высота неровностей профиля по десяти точкам).",
    "IT": "Квалитет (степень точности). Чем меньше число (IT6, IT7), тем выше точность изготовления.",
    "ES": "Верхнее отклонение отверстия (по ГОСТ 25346).",
    "ei": "Нижнее отклонение вала (по ГОСТ 25346).",
    "ТПКО": "Технико-производственные контрольные операции (комплекс требований к материалу и контролю).",
    "ГОСТ 2.308": "ЕСКД. ПРАКТИЧЕСКАЯ КАРТОЧКА: Проверка ДФР (соосность, параллельность). ТЕХНОЛОГ: Проверить биение в центрах.",
    "ГОСТ 2.309": "ЕСКД. ПРАКТИЧЕСКАЯ КАРТОЧКА: Обозначение шероховатости. ТЕХНОЛОГ: Выбрать чистовой инструмент (пластина с радиусом 0.4-0.8).",
    "ГОСТ 2.307": "ЕСКД. ПРАКТИЧЕСКАЯ КАРТОЧКА: Нанесение размеров. ТЕХНОЛОГ: Выделить критические размеры для ОТК.",
    "ГОСТ 3.1404": "ЕСТД. ПРАКТИЧЕСКАЯ КАРТОЧКА: Формы техкарт. ТЕХНОЛОГ: Заполнить графы To, Tv, Tpz.",
    "ГОСТ 2590": "Прокат стальной. ТЕХНОЛОГ: Проверить кривизну прутка перед мехобработкой."
}

OP_DEPENDENCIES = {
    "ПОКРАСКА": ["СВАРКА", "МЕХОБРАБОТКА", "ТЕРМООБРАБОТКА"],
    "ГАЛЬВАНИКА": ["МЕХОБРАБОТКА", "ТЕРМООБРАБОТКА"],
    "ТЕРМООБРАБОТКА": ["ЧЕРНОВАЯ ОБРАБОТКА"],
    "ШЛИФОВАНИЕ": ["ТЕРМООБРАБОТКА", "ЧИСТОВОЕ ТОЧЕНИЕ"]
}

ROUGHNESS_TO_OP = {
    0.4: "ШЛИФОВАНИЕ",
    0.8: "ШЛИФОВАНИЕ / ТОНКОЕ ТОЧЕНИЕ",
    1.6: "ЧИСТОВОЕ ТОЧЕНИЕ / ФРЕЗЕРОВАНИЕ",
    3.2: "ПОЛУЧИСТОВОЕ ТОЧЕНИЕ",
    6.3: "ЧЕРНОВОЕ ТОЧЕНИЕ"
}

TOOL_DATABASE = {
    "Sandvik Coromant": {
        "Точение": ["CNMG 120408-PM 4325", "DNMG 150408-MF 1115", "WNMG 080408-PR 4315", "CoroTurn 107 (позитивные пластины)"],
        "Фрезерование": ["CoroMill 390 (концевые)", "CoroMill 490 (торцевые)", "CoroMill 245", "CoroMill 745"],
        "Сверление": ["CoroDrill 860", "CoroDrill 880 (сменные пластины)", "CoroDrill 460"],
        "Резьбонарезание": ["CoroTap 100/200/300", "CoroThread 266 (пластины)"]
    },
    "Seco Tools": {
        "Точение": ["TP2501 (универсальный сплав)", "Duratomic TP1501", "TK2001 (чугун)", "Пластины CCMT, DCMT"],
        "Фрезерование": ["Turbo 10", "Square 6", "Quattromill", "Jabro-Solid2 (монолитные)"],
        "Сверление": ["Feedmax (монолитные)", "Perfomax (сменные головки)", "SD542"],
        "Отрезка/Канавки": ["150.10 (система X4)"]
    },
    "Walter / Titex / Prototyp": {
        "Точение": ["Tiger·tec Silver (WPP20S)", "WMP20S (универсальный)", "WKK20S (чугун)"],
        "Фрезерование": ["M4002", "M4132", "MC326 Advance", "F4042"],
        "Сверление": ["DC170 Supreme", "DC150 Perform", "X·treme Evo"],
        "Резьбонарезание": ["Paradur Eco Plus", "Prototyp Paradur N"]
    },
    "Отечественный инструмент (ГОСТ)": {
        "Точение": ["Резцы проходные ГОСТ 18878-73", "Резцы подрезные ГОСТ 18880-73", "Пластины ВК8, Т15К6, Т5К10"],
        "Фрезерование": ["Фрезы концевые ГОСТ 17025-71", "Фрезы торцевые ГОСТ 24359-80", "Фрезы Р6M5, Р18"],
        "Сверление": ["Сверла спиральные ГОСТ 10902-77", "Сверла с к/х ГОСТ 10903-77", "Сверла ВК8, Р6М5"],
        "Резьбонарезание": ["Метчики машинно-ручные ГОСТ 3266-81", "Плашки круглые ГОСТ 9740-71"]
    }
}


# --- АДМИНИСТРАТОР СПРАВОЧНИКОВ ---

DIRECTORY_CATALOGS = ["Материалы", "Оборудование", "Инструмент", "ГОСТы"]


def init_admin_db() -> None:
    """Создает таблицы справочников и аудита, затем заполняет стартовыми данными."""
    with _connect_history_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS directory_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog TEXT NOT NULL,
                category TEXT,
                record_key TEXT NOT NULL,
                record_value TEXT,
                price REAL,
                metadata_json TEXT,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                version INTEGER NOT NULL DEFAULT 1,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                changed_at TEXT NOT NULL,
                user_name TEXT,
                role TEXT,
                action TEXT NOT NULL,
                catalog TEXT,
                record_id INTEGER,
                record_key TEXT,
                old_value TEXT,
                new_value TEXT,
                batch_id TEXT
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_directory_records_catalog "
            "ON directory_records(catalog, is_deleted, record_key)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_audit_log_batch "
            "ON audit_log(batch_id, id DESC)"
        )
    _seed_default_directories()


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _record_snapshot(row: sqlite3.Row | dict | None) -> str:
    if not row:
        return ""
    data = dict(row)
    return json.dumps(data, ensure_ascii=False)


def _log_audit(
    conn,
    *,
    user_name: str,
    role: str,
    action: str,
    catalog: str,
    record_id: int | None,
    record_key: str,
    old_value: str,
    new_value: str,
    batch_id: str | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_log
            (changed_at, user_name, role, action, catalog, record_id, record_key, old_value, new_value, batch_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (_now_iso(), user_name, role, action, catalog, record_id, record_key, old_value, new_value, batch_id),
    )


def _seed_default_directories() -> None:
    with _connect_history_db() as conn:
        row = conn.execute("SELECT COUNT(*) FROM directory_records").fetchone()
        if row and int(row[0]) > 0:
            return

    seed_rows = []
    for category, materials in GOST_MATERIAL_DATABASE.items():
        for key, value in materials.items():
            seed_rows.append(("Материалы", category, key, value, None, {}))
    for key, value in STANDARD_STEELS.items():
        seed_rows.append(("Материалы", "Свойства сталей", key, value, None, {}))
    for vendor, operations in TOOL_DATABASE.items():
        for operation, items in operations.items():
            for item in items:
                seed_rows.append(("Инструмент", f"{vendor} / {operation}", item, vendor, None, {"operation": operation}))
    for key, value in GLOSSARY_DB.items():
        if "ГОСТ" in key.upper():
            seed_rows.append(("ГОСТы", "Стандарты", key, value, None, {}))
    for key, value in {
        "Токарный станок с ЧПУ": "Универсальное токарное оборудование для тел вращения.",
        "Фрезерный обрабатывающий центр": "Оборудование для фрезерования, сверления и растачивания.",
        "Круглошлифовальный станок": "Оборудование для чистовой обработки наружных цилиндрических поверхностей.",
    }.items():
        seed_rows.append(("Оборудование", "Базовое оборудование", key, value, None, {}))

    with _connect_history_db() as conn:
        for catalog, category, key, value, price, metadata in seed_rows:
            conn.execute(
                """
                INSERT INTO directory_records
                    (catalog, category, record_key, record_value, price, metadata_json, is_deleted, version, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?)
                """,
                (catalog, category, key, value, price, json.dumps(metadata, ensure_ascii=False), _now_iso()),
            )


def _row_to_dict(row) -> dict:
    if not row:
        return {}
    data = dict(row)
    try:
        data["metadata"] = json.loads(data.get("metadata_json") or "{}")
    except json.JSONDecodeError:
        data["metadata"] = {}
    return data


def list_directory_records(
    catalog: str,
    search: str = "",
    category: str = "",
    include_deleted: bool = False,
) -> list[dict]:
    init_admin_db()
    where = ["catalog = ?"]
    params: list = [catalog]
    if not include_deleted:
        where.append("is_deleted = 0")
    if category:
        where.append("category = ?")
        params.append(category)
    if search:
        where.append("(record_key LIKE ? OR record_value LIKE ? OR category LIKE ?)")
        like = f"%{search}%"
        params.extend([like, like, like])
    query = (
        "SELECT id, catalog, category, record_key, record_value, price, metadata_json, "
        "is_deleted, version, updated_at FROM directory_records WHERE "
        + " AND ".join(where)
        + " ORDER BY category, record_key"
    )
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(query, params).fetchall()
    return [_row_to_dict(row) for row in rows]


def list_directory_categories(catalog: str) -> list[str]:
    init_admin_db()
    with _connect_history_db() as conn:
        rows = conn.execute(
            "SELECT DISTINCT category FROM directory_records "
            "WHERE catalog = ? AND is_deleted = 0 AND COALESCE(category, '') <> '' ORDER BY category",
            (catalog,),
        ).fetchall()
    return [row[0] for row in rows]


def get_directory_record(record_id: int) -> dict:
    init_admin_db()
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, catalog, category, record_key, record_value, price, metadata_json, "
            "is_deleted, version, updated_at FROM directory_records WHERE id = ?",
            (record_id,),
        ).fetchone()
    return _row_to_dict(row)


def _parse_price(value) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(str(value).strip().replace(" ", "").replace(",", "."))
    except ValueError as exc:
        raise ValueError(f"Цена должна быть числом, получено: {value}") from exc


def save_directory_record(
    *,
    catalog: str,
    category: str,
    record_key: str,
    record_value: str,
    price=None,
    metadata: dict | None = None,
    user_name: str = "",
    role: str = "",
    record_id: int | None = None,
    batch_id: str | None = None,
) -> dict:
    init_admin_db()
    if catalog not in DIRECTORY_CATALOGS:
        raise ValueError(f"Неизвестный справочник: {catalog}")
    record_key = str(record_key or "").strip()
    if not record_key:
        raise ValueError("Ключ записи обязателен")
    parsed_price = _parse_price(price)
    category = str(category or "").strip()
    record_value = str(record_value or "").strip()
    metadata_json = json.dumps(metadata or {}, ensure_ascii=False)

    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        old_row = None
        if record_id:
            old_row = conn.execute("SELECT * FROM directory_records WHERE id = ?", (record_id,)).fetchone()
        else:
            old_row = conn.execute(
                "SELECT * FROM directory_records WHERE catalog = ? AND category = ? AND record_key = ? "
                "AND is_deleted = 0 ORDER BY id DESC LIMIT 1",
                (catalog, category, record_key),
            ).fetchone()

        if old_row:
            conn.execute(
                """
                UPDATE directory_records
                SET category = ?, record_key = ?, record_value = ?, price = ?, metadata_json = ?,
                    version = version + 1, updated_at = ?, is_deleted = 0
                WHERE id = ?
                """,
                (category, record_key, record_value, parsed_price, metadata_json, _now_iso(), old_row["id"]),
            )
            saved_id = old_row["id"]
            action = "UPDATE"
            old_value = _record_snapshot(old_row)
        else:
            cur = conn.execute(
                """
                INSERT INTO directory_records
                    (catalog, category, record_key, record_value, price, metadata_json, is_deleted, version, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?)
                """,
                (catalog, category, record_key, record_value, parsed_price, metadata_json, _now_iso()),
            )
            saved_id = int(cur.lastrowid)
            action = "CREATE"
            old_value = ""

        new_row = conn.execute("SELECT * FROM directory_records WHERE id = ?", (saved_id,)).fetchone()
        _log_audit(
            conn,
            user_name=user_name,
            role=role,
            action=action,
            catalog=catalog,
            record_id=saved_id,
            record_key=record_key,
            old_value=old_value,
            new_value=_record_snapshot(new_row),
            batch_id=batch_id,
        )
    return get_directory_record(saved_id)


def soft_delete_directory_record(record_id: int, user_name: str = "", role: str = "") -> None:
    init_admin_db()
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        old_row = conn.execute("SELECT * FROM directory_records WHERE id = ?", (record_id,)).fetchone()
        if not old_row:
            return
        conn.execute(
            "UPDATE directory_records SET is_deleted = 1, version = version + 1, updated_at = ? WHERE id = ?",
            (_now_iso(), record_id),
        )
        new_row = conn.execute("SELECT * FROM directory_records WHERE id = ?", (record_id,)).fetchone()
        _log_audit(
            conn,
            user_name=user_name,
            role=role,
            action="DELETE",
            catalog=old_row["catalog"],
            record_id=record_id,
            record_key=old_row["record_key"],
            old_value=_record_snapshot(old_row),
            new_value=_record_snapshot(new_row),
        )


def _read_tabular_file(file_path: str) -> list[dict]:
    path = Path(file_path)
    if path.suffix.lower() in (".xlsx", ".xls"):
        try:
            import pandas as pd
        except ImportError as exc:
            raise RuntimeError("Для импорта Excel нужен pandas/openpyxl") from exc
        df = pd.read_excel(path)
        return [
            {str(k).strip(): ("" if v is None else v) for k, v in row.items()}
            for row in df.to_dict(orient="records")
        ]

    import csv

    for encoding in ("utf-8-sig", "cp1251"):
        try:
            with open(path, "r", encoding=encoding, newline="") as f:
                sample = f.read(2048)
                f.seek(0)
                try:
                    dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
                except csv.Error:
                    return [dict(row) for row in csv.DictReader(f, delimiter=";")]
                return [dict(row) for row in csv.DictReader(f, dialect=dialect)]
        except UnicodeDecodeError:
            continue
    raise ValueError("Не удалось прочитать файл импорта")


def _pick(row: dict, *names: str):
    normalized = {str(k).strip().lower(): v for k, v in row.items()}
    for name in names:
        if name.lower() in normalized:
            return normalized[name.lower()]
    return ""


def import_directory_records(file_path: str, catalog: str, user_name: str = "", role: str = "") -> dict:
    init_admin_db()
    rows = _read_tabular_file(file_path)
    if not rows:
        raise ValueError("Файл импорта пуст")

    batch_id = f"import-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    seen = set()
    imported = 0
    errors = []
    for idx, row in enumerate(rows, start=2):
        category = str(_pick(row, "category", "категория", "группа", "раздел") or "").strip()
        key = str(_pick(row, "key", "name", "название", "наименование", "марка", "шифр", "код") or "").strip()
        value = str(_pick(row, "value", "description", "описание", "значение", "комментарий") or "").strip()
        price = _pick(row, "price", "цена", "стоимость", "руб", "руб/кг")
        if not key:
            errors.append(f"Строка {idx}: нет ключевого поля")
            continue
        duplicate_key = (catalog, category, key)
        if duplicate_key in seen:
            errors.append(f"Строка {idx}: дубль в файле по ключу '{key}'")
            continue
        seen.add(duplicate_key)
        try:
            save_directory_record(
                catalog=catalog,
                category=category,
                record_key=key,
                record_value=value,
                price=price,
                metadata={"source_file": str(file_path)},
                user_name=user_name,
                role=role,
                batch_id=batch_id,
            )
            imported += 1
        except Exception as exc:
            errors.append(f"Строка {idx}: {exc}")

    if imported == 0 and errors:
        raise ValueError("Импорт не выполнен: " + "; ".join(errors[:5]))
    return {"batch_id": batch_id, "imported": imported, "errors": errors}


def rollback_last_import(user_name: str = "", role: str = "") -> dict:
    init_admin_db()
    with _connect_history_db() as conn:
        conn.row_factory = sqlite3.Row
        batch_row = conn.execute(
            "SELECT batch_id FROM audit_log WHERE batch_id IS NOT NULL "
            "ORDER BY datetime(changed_at) DESC, id DESC LIMIT 1"
        ).fetchone()
        if not batch_row:
            return {"rolled_back": 0, "batch_id": None}
        batch_id = batch_row["batch_id"]
        logs = conn.execute(
            "SELECT * FROM audit_log WHERE batch_id = ? ORDER BY id DESC",
            (batch_id,),
        ).fetchall()
        rolled_back = 0
        for log in logs:
            old_value = json.loads(log["old_value"]) if log["old_value"] else None
            new_value = json.loads(log["new_value"]) if log["new_value"] else None
            if log["action"] == "CREATE" and new_value:
                conn.execute(
                    "UPDATE directory_records SET is_deleted = 1, version = version + 1, updated_at = ? WHERE id = ?",
                    (_now_iso(), new_value["id"]),
                )
                rolled_back += 1
            elif log["action"] == "UPDATE" and old_value:
                conn.execute(
                    """
                    UPDATE directory_records
                    SET catalog = ?, category = ?, record_key = ?, record_value = ?, price = ?,
                        metadata_json = ?, is_deleted = ?, version = version + 1, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        old_value["catalog"],
                        old_value.get("category"),
                        old_value["record_key"],
                        old_value.get("record_value"),
                        old_value.get("price"),
                        old_value.get("metadata_json"),
                        old_value.get("is_deleted", 0),
                        _now_iso(),
                        old_value["id"],
                    ),
                )
                rolled_back += 1
        _log_audit(
            conn,
            user_name=user_name,
            role=role,
            action="ROLLBACK_IMPORT",
            catalog="",
            record_id=None,
            record_key=batch_id,
            old_value="",
            new_value=json.dumps({"rolled_back": rolled_back}, ensure_ascii=False),
        )
    return {"rolled_back": rolled_back, "batch_id": batch_id}
