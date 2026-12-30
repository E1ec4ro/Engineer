import io
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from PIL import Image

from utils import extract_norming_data


@dataclass
class GostOperation:
    number: str
    name: str
    operation_type: str
    equipment: str = ""
    tool: str = ""
    to_min: float = 0.0
    tv_min: float = 0.0
    tpz_min: float = 0.0
    tsht_min: float = 0.0
    transitions: List[str] = field(default_factory=list)


@dataclass
class GostDocData:
    part_name: str
    route: List[str]
    operations: List[GostOperation]
    technologist: str
    norm_controller: str
    drawing_image: Optional[Image.Image] = None
    source_report: str = ""


class GostDocGenerator:
    """Генератор комплекта ЕСТД: карта эскизов, маршрутная карта и операционные карты."""

    TRANSITIONS_BY_TYPE = {
        "Токарная": [
            "Установить и закрепить заготовку по базовой поверхности.",
            "Выполнить черновое точение с оставлением припуска под чистовую обработку.",
            "Выполнить чистовое точение критичных диаметров.",
            "Снять фаски, удалить заусенцы, выполнить межоперационный контроль.",
        ],
        "Фрезерная": [
            "Установить заготовку на технологические базы.",
            "Выполнить черновое фрезерование плоскостей и уступов.",
            "Выполнить чистовое фрезерование по заданным размерам.",
            "Проверить параллельность, перпендикулярность и шероховатость.",
        ],
        "Термическая": [
            "Подготовить деталь к термической обработке и очистить поверхности.",
            "Выполнить нагрев по технологическому режиму.",
            "Выполнить выдержку и охлаждение согласно материалу детали.",
            "Провести контроль твердости и деформаций после обработки.",
        ],
    }

    def __init__(self, data: GostDocData):
        self.data = data

    @classmethod
    def from_report(
        cls,
        report_text: str,
        drawing_image: Optional[Image.Image],
        technologist: str,
        norm_controller: str,
        enterprise_settings=None,
    ) -> "GostDocGenerator":
        part_name = cls._extract_part_name(report_text)
        operations = cls._extract_operations(report_text, enterprise_settings)
        route = [op.name for op in operations]
        return cls(
            GostDocData(
                part_name=part_name,
                route=route,
                operations=operations,
                technologist=technologist,
                norm_controller=norm_controller,
                drawing_image=drawing_image,
                source_report=report_text,
            )
        )

    def save_docx(self, filename: str) -> str:
        from docx import Document
        from docx.enum.section import WD_ORIENT
        from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
        from docx.shared import Cm, Pt

        doc = Document()
        section = doc.sections[0]
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width = Cm(29.7)
        section.page_height = Cm(21)
        section.left_margin = Cm(1.2)
        section.right_margin = Cm(1.2)
        section.top_margin = Cm(1.0)
        section.bottom_margin = Cm(1.0)

        self._set_normal_style(doc)
        self._add_sketch_card(doc)
        doc.add_page_break()
        self._add_route_card(doc)
        for op in self.data.operations:
            doc.add_page_break()
            self._add_operation_card(doc, op)
        doc.save(filename)
        return filename

    def save_pdf(self, docx_path: str, pdf_path: Optional[str] = None) -> str:
        try:
            from docx2pdf import convert
        except ImportError as exc:
            raise RuntimeError("Для экспорта PDF установите пакет docx2pdf: pip install docx2pdf") from exc
        pdf_path = pdf_path or os.path.splitext(docx_path)[0] + ".pdf"
        convert(docx_path, pdf_path)
        return pdf_path

    @staticmethod
    def _set_normal_style(doc) -> None:
        from docx.shared import Pt

        style = doc.styles["Normal"]
        style.font.name = "Times New Roman"
        style.font.size = Pt(9)

    def _add_title_block(self, doc, doc_type: str, form: str):
        from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
        from docx.shared import Pt

        today = datetime.now().strftime("%d.%m.%Y")
        table = doc.add_table(rows=4, cols=6)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        rows = [
            ["ЕСТД", doc_type, f"Форма: {form}", "ГОСТ 3.1118 / ГОСТ 3.1404", "Дата", today],
            ["Деталь", self.data.part_name, "Разработал", self.data.technologist, "Проверил", self.data.norm_controller],
            ["Документ", "SMART ENGINEER PRO", "Лист", "1", "Листов", ""],
            ["Обозначение", "Автоматически сформировано", "Подпись", "", "Н.контроль", self.data.norm_controller],
        ]
        for row_idx, row in enumerate(rows):
            for col_idx, value in enumerate(row):
                cell = table.cell(row_idx, col_idx)
                cell.text = str(value)
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                for p in cell.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(8)
        doc.add_paragraph("")
        return table

    def _add_sketch_card(self, doc) -> None:
        from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
        from docx.shared import Cm

        self._add_title_block(doc, "КАРТА ЭСКИЗОВ (КЭ)", "ГОСТ рамка эскиза")
        frame = doc.add_table(rows=1, cols=1)
        frame.style = "Table Grid"
        frame.alignment = WD_TABLE_ALIGNMENT.CENTER
        cell = frame.cell(0, 0)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        p.alignment = 1
        if self.data.drawing_image:
            img = self.data.drawing_image.copy()
            img.thumbnail((1400, 800))
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            buf.seek(0)
            p.add_run().add_picture(buf, width=Cm(23))
        else:
            p.add_run("Эскиз не приложен")
        doc.add_paragraph("Рамка КЭ: изображение чертежа размещено в поле эскиза для комплекта ЕСТД.")

    def _add_route_card(self, doc) -> None:
        from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
        from docx.shared import Pt

        self._add_title_block(doc, "МАРШРУТНАЯ КАРТА (МК)", "ГОСТ 3.1118")
        table = doc.add_table(rows=1, cols=6)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        headers = ["А", "Б", "В", "Т", "Л", "И"]
        descriptions = [
            "Цех / участок",
            "Операция",
            "Оборудование",
            "Норма времени",
            "Разряд / исполнитель",
            "Инструмент / оснащение",
        ]
        for idx, header in enumerate(headers):
            cell = table.rows[0].cells[idx]
            cell.text = f"{header}\n{descriptions[idx]}"
        for op in self.data.operations:
            row = table.add_row().cells
            row[0].text = "Механообработка" if op.operation_type != "Термическая" else "Термоучасток"
            row[1].text = f"{op.number}. {op.name}"
            row[2].text = op.equipment or self._default_equipment(op.operation_type)
            row[3].text = self._format_time(op)
            row[4].text = "Технолог / оператор"
            row[5].text = op.tool or "По карте инструмента"
        self._format_table(table, Pt(8))

    def _add_operation_card(self, doc, op: GostOperation) -> None:
        from docx.enum.table import WD_TABLE_ALIGNMENT
        from docx.shared import Pt

        self._add_title_block(doc, f"ОПЕРАЦИОННАЯ КАРТА (ОК) {op.operation_type.upper()}", "ГОСТ 3.1404")
        info = doc.add_table(rows=3, cols=4)
        info.style = "Table Grid"
        info.alignment = WD_TABLE_ALIGNMENT.CENTER
        rows = [
            ["Операция", f"{op.number}. {op.name}", "Оборудование", op.equipment or self._default_equipment(op.operation_type)],
            ["Инструмент", op.tool or "По карте инструмента", "Тип операции", op.operation_type],
            ["To/Tv/Tpz/Тшт", self._format_time(op), "Контроль", "ОТК по критичным размерам"],
        ]
        for r_idx, row_data in enumerate(rows):
            for c_idx, value in enumerate(row_data):
                info.cell(r_idx, c_idx).text = str(value)
        self._format_table(info, Pt(8))
        doc.add_paragraph("")

        table = doc.add_table(rows=1, cols=6)
        table.style = "Table Grid"
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        headers = ["А", "Б", "В", "Т", "Л", "И"]
        descriptions = ["Номер", "Переход", "Режим / содержание", "Время", "Контроль", "Инструмент"]
        for idx, header in enumerate(headers):
            table.rows[0].cells[idx].text = f"{header}\n{descriptions[idx]}"
        for idx, transition in enumerate(op.transitions or self.TRANSITIONS_BY_TYPE.get(op.operation_type, []), start=1):
            row = table.add_row().cells
            row[0].text = str(idx)
            row[1].text = transition
            row[2].text = self._mode_hint(op.operation_type)
            row[3].text = self._format_time(op) if idx == 1 else ""
            row[4].text = "Визуальный и измерительный контроль" if idx == len(op.transitions or self.TRANSITIONS_BY_TYPE.get(op.operation_type, [])) else ""
            row[5].text = op.tool or "Назначить по материалу"
        self._format_table(table, Pt(8))

    @staticmethod
    def _format_table(table, font_size) -> None:
        from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT

        for row in table.rows:
            for cell in row.cells:
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                for p in cell.paragraphs:
                    for run in p.runs:
                        run.font.size = font_size

    @classmethod
    def _extract_part_name(cls, text: str) -> str:
        match = re.search(r"НАИМЕНОВАНИЕ:\s*(.+)", text or "", re.IGNORECASE)
        if match:
            return match.group(1).strip()[:120]
        return "Деталь по чертежу"

    @classmethod
    def _extract_operations(cls, text: str, enterprise_settings=None) -> List[GostOperation]:
        norm_rows = extract_norming_data(text or "", enterprise_settings)
        operations: List[GostOperation] = []
        for idx, row in enumerate(norm_rows, start=1):
            name = str(row.get("Операция") or f"Операция {idx}").strip()
            if name.lower().startswith(("итог", "всего", "суммар", "общее")):
                continue
            op_type = cls._detect_operation_type(name)
            operations.append(
                GostOperation(
                    number=f"{idx:03d}",
                    name=name,
                    operation_type=op_type,
                    equipment=cls._default_equipment(op_type),
                    tool=cls._extract_tool_for_operation(text, name),
                    to_min=float(row.get("To (мин)", 0) or 0),
                    tv_min=float(row.get("Tv (мин)", 0) or 0),
                    tpz_min=float(row.get("Tpz (мин)", 0) or 0),
                    tsht_min=float(row.get("Тшт (мин)", row.get("Время (мин)", 0)) or 0),
                    transitions=cls.TRANSITIONS_BY_TYPE.get(op_type, []),
                )
            )
        if not operations:
            operations = [
                GostOperation(
                    number="005",
                    name="Подготовительная",
                    operation_type="Фрезерная",
                    equipment=cls._default_equipment("Фрезерная"),
                    transitions=cls.TRANSITIONS_BY_TYPE["Фрезерная"],
                )
            ]
        return operations

    @staticmethod
    def _detect_operation_type(name: str) -> str:
        lower = name.lower()
        if any(word in lower for word in ("токар", "точен", "расточ", "подрез")):
            return "Токарная"
        if any(word in lower for word in ("терм", "закал", "отпуск", "нагрев")):
            return "Термическая"
        return "Фрезерная"

    @staticmethod
    def _default_equipment(operation_type: str) -> str:
        return {
            "Токарная": "Токарный станок с ЧПУ",
            "Фрезерная": "Фрезерный обрабатывающий центр",
            "Термическая": "Термическая печь",
        }.get(operation_type, "Универсальное оборудование")

    @staticmethod
    def _extract_tool_for_operation(text: str, operation_name: str) -> str:
        tool_match = re.search(r"ИНСТРУМЕНТ ПО ОПЕРАЦИЯМ:?([\s\S]*?)(?=\n[A-ZА-Я\s]+:|$)", text or "", re.IGNORECASE)
        if not tool_match:
            return ""
        block = tool_match.group(1)
        op_words = [w.lower() for w in re.findall(r"[А-Яа-яA-Za-z0-9]+", operation_name) if len(w) > 4]
        for line in block.splitlines():
            lower = line.lower()
            if any(word in lower for word in op_words):
                return line.strip()[:180]
        first = next((line.strip() for line in block.splitlines() if line.strip()), "")
        return first[:180]

    @staticmethod
    def _format_time(op: GostOperation) -> str:
        if op.to_min or op.tv_min or op.tpz_min or op.tsht_min:
            return f"To={op.to_min:.2f}; Tv={op.tv_min:.2f}; Tpz={op.tpz_min:.2f}; Тшт={op.tsht_min:.2f} мин"
        return "По нормированию"

    @staticmethod
    def _mode_hint(operation_type: str) -> str:
        return {
            "Токарная": "Vc, n, f, ap по материалу и инструменту",
            "Фрезерная": "Vc, n, fz, ap, ae по материалу и фрезе",
            "Термическая": "Температура, выдержка, среда охлаждения",
        }.get(operation_type, "Режим назначить технологом")
