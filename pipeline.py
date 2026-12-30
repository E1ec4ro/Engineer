"""
Общая логика анализа чертежа: постобработка ответа ИИ (результат, ТП, ОТК, глоссарий).
Используется десктопом (main.py) и веб-сервером.
"""
import re
from typing import Any, Dict, List, Tuple

from database import GLOSSARY_DB, GOST_MATERIAL_DATABASE
from enterprise_settings import EnterpriseSettings
from utils import build_norming_summary, extract_economics_section

DFR_SYMBOLS = ["//", "⊥", "◎", "▱", "⌖"]


def line_display_tag(line: str) -> str:
    """Тег для подсветки строки результата (как в Tk textbox)."""
    if re.search(r"IT[0-6]\b", line, re.IGNORECASE):
        return "it6"
    if any(s in line for s in DFR_SYMBOLS):
        return "dfr"
    return ""


def process_ai_output(final_clean: str, enterprise_settings: EnterpriseSettings | None = None) -> Dict[str, Any]:
    """Преобразует сырой текст анализа в поля для вкладок и отображения."""
    validation_messages: List[Tuple[str, str]] = []
    glossary_found: Dict[str, str] = {}
    otk_items: List[str] = []
    dfr_symbols = DFR_SYMBOLS

    name_match = re.search(r"НАИМЕНОВАНИЕ:\s*(.*)", final_clean, re.IGNORECASE)
    if name_match and not re.match(r"^[A-ZА-Я]{4}\.\d{6}\.\d{3}", name_match.group(1).strip()):
        validation_messages.append(
            ("❌ ОШИБКА: НАРУШЕН ГОСТ 2.109-73 (ОТСУТСТВУЕТ ШИФР)\n", "error")
        )

    size_matches = re.finditer(
        r"Ø?\s*(\d+(?:[.,]\d+)?)\s*([+-]\d+(?:[.,]\d+)?|[hHjJ][sS]?\d+|IT\d+|[A-Z]\d+)",
        final_clean,
        re.IGNORECASE,
    )
    for m in size_matches:
        size_val, tol_val = m.group(1), m.group(2)
        quality_match = re.search(r"(?:[hHjJ][sS]?|IT|[A-Z])([0-9])\b", tol_val, re.IGNORECASE)
        if quality_match:
            otk_items.append(
                f"РАЗМЕР С КВАЛИТЕТОМ: {size_val} {tol_val} (IT{quality_match.group(1)}) -> КОНТРОЛЬ ОТК"
            )
        elif re.search(r"[+-]\s*\d+[.,]\d+", tol_val):
            otk_items.append(f"РАЗМЕР С ДОПУСКОМ: {size_val} {tol_val} -> КОНТРОЛЬ ОТК")

    for sym in dfr_symbols:
        if sym in final_clean:
            validation_messages.append(
                (f"📐 ОБНАРУЖЕН ДОПУСК ФОРМЫ/РАСПОЛОЖЕНИЯ: {sym}\n", "dfr")
            )

    for category, steels in GOST_MATERIAL_DATABASE.items():
        for steel in steels:
            if steel.lower() in final_clean.lower():
                validation_messages.append(
                    (f"✅ МАТЕРИАЛ ПОДТВЕРЖДЕН: {steel} ({category})\n", "warning")
                )
                break

    for term, desc in GLOSSARY_DB.items():
        if term.lower() in final_clean.lower():
            glossary_found[term] = desc

    result_parts: List[str] = []
    for msg, _tag in validation_messages:
        result_parts.append(msg)
    if validation_messages:
        result_parts.append("\n" + "-" * 50 + "\n\n")

    body_lines: List[Dict[str, str]] = []
    for line in final_clean.split("\n"):
        lt = line_display_tag(line)
        body_lines.append({"text": line + "\n", "tag": lt})
        result_parts.append(line + "\n")

    result_text = "".join(result_parts)

    tech_content = ""
    tech_match = re.search(
        r"(?:ПОСЛЕДОВАТЕЛЬНОСТЬ|ОПЕРАЦИЙ|ТЕХНОЛОГИЧЕСКИЙ).*?:(.*?)(?=ЭКОНОМИЧЕСКИЙ|РАСШИФРОВКА|НОРМИРОВАНИЕ|$)",
        final_clean,
        re.S | re.I,
    )
    if tech_match:
        tech_content += (
            "ТЕХНОЛОГИЯ (ПОСЛЕДОВАТЕЛЬНОСТЬ):\n" + "=" * 30 + "\n" + tech_match.group(1).strip() + "\n\n"
        )

    modes_match = re.search(
        r"РЕЖИМЫ РЕЗАНИЯ:([\s\S]*?)(?=\n[A-ZА-Я\s]+:|$)", final_clean, re.IGNORECASE | re.S
    )
    if modes_match:
        tech_content += (
            "РАСЧЕТНЫЕ РЕЖИМЫ РЕЗАНИЯ:\n" + "=" * 30 + "\n" + modes_match.group(1).strip() + "\n\n"
        )

    norm_match = re.search(
        r"НОРМИРОВАНИЕ ВРЕМЕНИ:?([\s\S]*?)(?=\n[A-ZА-Я\s]{3,}:|$)", final_clean, re.IGNORECASE | re.S
    )
    if norm_match:
        norm_text = norm_match.group(1).strip()
        if norm_text:
            tech_content += (
                "НОРМИРОВАНИЕ ВРЕМЕНИ (To, Tv, Tpz):\n" + "=" * 30 + "\n" + norm_text + "\n\n"
            )

    norming_summary = build_norming_summary(final_clean, enterprise_settings)
    if norming_summary:
        tech_content += norming_summary + "\n\n"

    if "мин" in final_clean.lower() and "НОРМИРОВАНИЕ ВРЕМЕНИ" not in tech_content:
        time_lines = [
            line.strip()
            for line in final_clean.split("\n")
            if "мин" in line.lower() and ":" in line
        ]
        if time_lines:
            tech_content += (
                "НОРМИРОВАНИЕ ВРЕМЕНИ (найдено в тексте):\n"
                + "=" * 30
                + "\n"
                + "\n".join(time_lines)
            )

    otk_text = ""
    if otk_items:
        otk_text = "СПИСОК КРИТИЧЕСКИХ РАЗМЕРОВ ДЛЯ КОНТРОЛЯ:\n" + "=" * 40 + "\n\n"
        for item in otk_items:
            otk_text += f"• {item}\n\n"

    glossary_text = ""
    if glossary_found:
        glossary_text = "НАЙДЕННЫЕ ТЕРМИНЫ И СТАНДАРТЫ:\n\n"
        for term, desc in glossary_found.items():
            glossary_text += f"• {term}: {desc}\n\n"

    return {
        "final_clean": final_clean,
        "result_text": result_text,
        "body_lines": body_lines,
        "tech_text": tech_content,
        "otk_text": otk_text,
        "glossary_text": glossary_text,
        "validation_messages": validation_messages,
    }


def run_drawing_analysis(ai_engine, image, enterprise_settings: EnterpriseSettings | None = None) -> Dict[str, Any]:
    """Полный цикл: вызов ИИ + постобработка."""
    enterprise_settings = enterprise_settings or EnterpriseSettings()
    final_clean, api_info = ai_engine.analyze_drawing(image, enterprise_settings)
    if "ИТОГО ПО ВРЕМЕНИ" not in final_clean.upper():
        summary = build_norming_summary(final_clean, enterprise_settings)
        if summary:
            final_clean = final_clean.rstrip() + "\n\n" + summary

    out = process_ai_output(final_clean, enterprise_settings)
    out["ok"] = True
    out["api_usage"] = api_info
    out["economics_text"] = extract_economics_section(final_clean)
    out["enterprise_settings"] = enterprise_settings.to_dict()
    return out
