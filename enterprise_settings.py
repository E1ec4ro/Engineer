import csv
import json
import io
from dataclasses import dataclass
from typing import Any, Dict, Optional

from config import LABOR_COST_PER_HOUR


def _to_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(" ", "").replace(",", ".")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _to_int(value: Any) -> Optional[int]:
    number = _to_float(value)
    if number is None or number <= 0:
        return None
    return int(round(number))


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def csv_text_to_settings_block(raw: str) -> str:
    """Преобразует CSV в компактный текст для передачи в промпт ИИ."""
    raw = (raw or "").strip()
    if not raw:
        return ""
    sample = raw[:2048]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        reader = csv.reader(io.StringIO(raw), dialect)
    except csv.Error:
        reader = csv.reader(io.StringIO(raw), delimiter=";")
    rows = [[cell.strip() for cell in row if cell.strip()] for row in reader]
    rows = [row for row in rows if row]
    if not rows:
        return ""

    header = rows[0]
    data_rows = rows[1:] if len(rows) > 1 else rows
    has_header = any(not _to_float(cell) for cell in header)
    if not has_header:
        data_rows = rows
        header = []

    formatted = []
    for row in data_rows:
        if header and len(header) == len(row):
            formatted.append("; ".join(f"{key}: {value}" for key, value in zip(header, row)))
        else:
            formatted.append("; ".join(row))
    return "\n".join(formatted)


@dataclass
class EnterpriseSettings:
    """Индивидуальные исходные данные предприятия для экономики и нормирования."""

    labor_cost_per_hour: Optional[float] = None
    employee_fot_per_month: Optional[float] = None
    working_hours_per_month: Optional[float] = 168.0
    default_material_price_per_kg: Optional[float] = None
    material_prices_text: str = ""
    tool_database_text: str = ""
    tool_cost_per_part: Optional[float] = None
    consumables_cost_per_part: Optional[float] = None
    overhead_percent: Optional[float] = None
    batch_size: Optional[int] = None

    @classmethod
    def from_dict(cls, raw: Optional[Dict[str, Any]]) -> "EnterpriseSettings":
        raw = raw or {}
        return cls(
            labor_cost_per_hour=_to_float(raw.get("labor_cost_per_hour")),
            employee_fot_per_month=_to_float(raw.get("employee_fot_per_month")),
            working_hours_per_month=_to_float(raw.get("working_hours_per_month")) or 168.0,
            default_material_price_per_kg=_to_float(raw.get("default_material_price_per_kg")),
            material_prices_text=_clean_text(raw.get("material_prices_text")),
            tool_database_text=_clean_text(raw.get("tool_database_text")),
            tool_cost_per_part=_to_float(raw.get("tool_cost_per_part")),
            consumables_cost_per_part=_to_float(raw.get("consumables_cost_per_part")),
            overhead_percent=_to_float(raw.get("overhead_percent")),
            batch_size=_to_int(raw.get("batch_size")),
        )

    @classmethod
    def from_json(cls, raw: Optional[str]) -> "EnterpriseSettings":
        if not raw:
            return cls()
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return cls()
        if not isinstance(data, dict):
            return cls()
        return cls.from_dict(data)

    def effective_labor_cost_per_hour(self) -> float:
        if self.labor_cost_per_hour and self.labor_cost_per_hour > 0:
            return self.labor_cost_per_hour
        if (
            self.employee_fot_per_month
            and self.employee_fot_per_month > 0
            and self.working_hours_per_month
            and self.working_hours_per_month > 0
        ):
            return self.employee_fot_per_month / self.working_hours_per_month
        return float(LABOR_COST_PER_HOUR)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "labor_cost_per_hour": self.labor_cost_per_hour,
            "employee_fot_per_month": self.employee_fot_per_month,
            "working_hours_per_month": self.working_hours_per_month,
            "default_material_price_per_kg": self.default_material_price_per_kg,
            "material_prices_text": self.material_prices_text,
            "tool_database_text": self.tool_database_text,
            "tool_cost_per_part": self.tool_cost_per_part,
            "consumables_cost_per_part": self.consumables_cost_per_part,
            "overhead_percent": self.overhead_percent,
            "batch_size": self.batch_size,
            "effective_labor_cost_per_hour": self.effective_labor_cost_per_hour(),
        }

    def to_storage_dict(self) -> Dict[str, Any]:
        """Сериализация для БД: только поля ввода, без вычисляемой ставки."""
        return {
            "labor_cost_per_hour": self.labor_cost_per_hour,
            "employee_fot_per_month": self.employee_fot_per_month,
            "working_hours_per_month": self.working_hours_per_month,
            "default_material_price_per_kg": self.default_material_price_per_kg,
            "material_prices_text": self.material_prices_text,
            "tool_database_text": self.tool_database_text,
            "tool_cost_per_part": self.tool_cost_per_part,
            "consumables_cost_per_part": self.consumables_cost_per_part,
            "overhead_percent": self.overhead_percent,
            "batch_size": self.batch_size,
        }

    def prompt_block(self) -> str:
        labor_rate = self.effective_labor_cost_per_hour()
        lines = [
            "ИСХОДНЫЕ ДАННЫЕ ПРЕДПРИЯТИЯ ДЛЯ РАСЧЕТОВ:",
            f"Эффективная ставка труда: {labor_rate:.2f} руб/час.",
        ]
        if self.labor_cost_per_hour:
            lines.append(f"Нормо час введен пользователем: {self.labor_cost_per_hour:.2f} руб/час.")
        if self.employee_fot_per_month:
            lines.append(
                f"ФОТ сотрудника: {self.employee_fot_per_month:.2f} руб/мес при "
                f"{self.working_hours_per_month:.2f} ч/мес."
            )
        if self.default_material_price_per_kg:
            lines.append(f"Цена материала по умолчанию: {self.default_material_price_per_kg:.2f} руб/кг.")
        if self.material_prices_text:
            lines.append(f"Закупочные цены материалов пользователя: {self.material_prices_text}.")
        if self.tool_database_text:
            lines.append(f"База инструмента пользователя: {self.tool_database_text}.")
        if self.tool_cost_per_part:
            lines.append(f"Инструментальная составляющая: {self.tool_cost_per_part:.2f} руб/дет.")
        if self.consumables_cost_per_part:
            lines.append(f"Расходники и СОЖ: {self.consumables_cost_per_part:.2f} руб/дет.")
        if self.overhead_percent is not None:
            lines.append(f"Накладные расходы: {self.overhead_percent:.2f} процентов от прямых затрат.")
        if self.batch_size:
            lines.append(f"Партия расчета: {self.batch_size} шт.")
        lines.append(
            "Если пользователь указал цену, ставку или базу инструмента, используй именно ее. "
            "Недостающие значения можно оценивать, но каждое такое значение помечай как допущение."
        )
        return "\n".join(lines)
