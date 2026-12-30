import io
import os
import re
from enterprise_settings import EnterpriseSettings


def save_to_word(content, image=None, title='ОТЧЕТ', filename='Report.docx'):
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    doc.add_heading(title, 0)
    
    if image:
        try:
            img_byte_arr = io.BytesIO()
            image.save(img_byte_arr, format='PNG')
            img_byte_arr.seek(0)
            doc.add_picture(img_byte_arr, width=Pt(450))
            doc.add_paragraph("\n")
        except Exception as e:
            print(f"Ошибка при добавлении изображения в Word: {e}")

    # Добавляем содержимое
    if isinstance(content, str):
        doc.add_paragraph(content)
    else:
        for line in content.split('\n'):
            p = doc.add_paragraph(line)
            if '=' in line or '[' in line:
                p.runs[0].bold = True
                
    doc.save(filename)
    return filename

def save_to_excel(data, filename='Data.xlsx'):
    if data:
        import pandas as pd

        df = pd.DataFrame(data)
        df.to_excel(filename, index=False)
        return filename
    return None

def extract_economics_section(content: str) -> str:
    """Текст блока ЭКОНОМИЧЕСКИЙ РАСЧЕТ из отчёта ИИ (без заголовка). Пустая строка, если блок не найден."""
    econ_match = re.search(
        r"ЭКОНОМИЧЕСКИЙ РАСЧЕТ:?([\s\S]*?)(?=\n[A-ZА-Я\s]+:|$)", content, re.IGNORECASE
    )
    if not econ_match:
        return ""
    return econ_match.group(1).strip()


def build_economic_rows_from_report(content: str) -> list:
    """Строки для листа Excel из блока экономического расчёта (как в десктопе)."""
    block = extract_economics_section(content)
    data = []
    if block:
        for l in block.split("\n"):
            if ":" in l:
                k, v = l.split(":", 1)
                data.append({"Параметр": k.strip(), "Значение": v.strip()})
    if not data:
        for line in content.split("\n"):
            if ":" in line and any(char.isdigit() for char in line):
                k, v = line.split(":", 1)
                if len(k.strip()) < 50:
                    data.append({"Параметр": k.strip(), "Значение": v.strip()})
    return data


def extract_norming_data(content, enterprise_settings=None):
    settings = enterprise_settings or EnterpriseSettings()
    labor_rate = settings.effective_labor_cost_per_hour()
    norm_data = []
    # Ищем по шаблону: любая строка, где есть название операции, двоеточие и число (минуты)
    time_pattern = r"([\w\sА-Яа-я]+):\s*([\d,.]+)\s*мин"
    time_matches = re.findall(time_pattern, content, re.IGNORECASE)
    
    if time_matches:
        for op, time_val in time_matches:
            try:
                t_min = float(time_val.replace(",", "."))
                norm_data.append({
                    "Операция": op.strip(),
                    "Время (мин)": t_min,
                    "Ставка труда (руб/час)": round(labor_rate, 2),
                    "Себестоимость труда (руб)": round((t_min / 60) * labor_rate, 2)
                })
            except ValueError:
                continue
                
    if not norm_data:
        norm_match = re.search(r"НОРМИРОВАНИЕ ВРЕМЕНИ:?([\s\S]*?)(?=\n[A-ZА-Я\s]{3,}:|$)", content, re.IGNORECASE | re.S)
        if norm_match:
            lines = norm_match.group(1).strip().split('\n')
            for line in lines:
                if ":" in line:
                    parts = line.split(":", 1)
                    op = parts[0]
                    times = parts[1]
                    to = re.search(r"To[=\s]*(\d+(?:[.,]\d+)?)", times)
                    tv = re.search(r"Tv[=\s]*(\d+(?:[.,]\d+)?)", times)
                    tpz = re.search(r"Tpz[=\s]*(\d+(?:[.,]\d+)?)", times)
                    t_sht_match = re.search(r"Тшт[=\s]*(\d+(?:[.,]\d+)?)", times, re.IGNORECASE)
                    
                    to_val = float(to.group(1).replace(",", ".")) if to else 0
                    tv_val = float(tv.group(1).replace(",", ".")) if tv else 0
                    tpz_val = float(tpz.group(1).replace(",", ".")) if tpz else 0
                    
                    t_sht = (
                        float(t_sht_match.group(1).replace(",", "."))
                        if t_sht_match
                        else to_val + tv_val
                    )
                    if t_sht == 0 and ("мин" in times):
                        only_min = re.search(r"(\d+(?:[.,]\d+)?)\s*мин", times)
                        if only_min:
                            t_sht = float(only_min.group(1).replace(",", "."))

                    if t_sht > 0 or tpz_val > 0:
                        cost = (t_sht / 60) * labor_rate
                        norm_data.append({
                            "Операция": op.strip(),
                            "To (мин)": to_val,
                            "Tv (мин)": tv_val,
                            "Tpz (мин)": tpz_val,
                            "Тшт (мин)": t_sht,
                            "Ставка труда (руб/час)": round(labor_rate, 2),
                            "Себестоимость труда (руб)": round(cost, 2)
                        })
    return norm_data


def build_norming_summary(content, enterprise_settings=None):
    """Понятная расшифровка и итог по времени для отчёта и вкладки технологии."""
    settings = enterprise_settings or EnterpriseSettings()
    rows = extract_norming_data(content, settings)
    if not rows:
        return ""

    operation_rows = [
        row for row in rows
        if not str(row.get("Операция", "")).strip().lower().startswith(("итог", "всего", "суммар", "общее"))
    ]
    if not operation_rows:
        operation_rows = rows

    total_t_sht = 0.0
    total_tpz = 0.0
    total_cost = 0.0
    for row in operation_rows:
        total_t_sht += float(row.get("Тшт (мин)", row.get("Время (мин)", 0)) or 0)
        total_tpz += float(row.get("Tpz (мин)", 0) or 0)
        total_cost += float(row.get("Себестоимость труда (руб)", 0) or 0)

    total_time = total_t_sht + total_tpz
    labor_rate = settings.effective_labor_cost_per_hour()
    return (
        "РАСШИФРОВКА НОРМИРОВАНИЯ ВРЕМЕНИ:\n"
        "To: основное машинное время, когда станок непосредственно обрабатывает деталь.\n"
        "Tv: вспомогательное время на установку, снятие, измерение, подвод и отвод инструмента.\n"
        "Tpz: подготовительно заключительное время на наладку, подготовку инструмента и запуск партии.\n"
        "Тшт: штучное время одной детали, обычно To + Tv без распределения Tpz.\n\n"
        "ИТОГО ПО ВРЕМЕНИ:\n"
        f"Суммарное Тшт по операциям: {total_t_sht:.2f} мин.\n"
        f"Суммарное Tpz: {total_tpz:.2f} мин.\n"
        f"Общее время с Tpz: {total_time:.2f} мин ({total_time / 60:.2f} ч).\n"
        f"Ставка труда: {labor_rate:.2f} руб/час.\n"
        f"Итоговая трудовая себестоимость по Тшт: {total_cost:.2f} руб."
    )
