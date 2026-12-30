import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import customtkinter as ctk
from PIL import Image, ImageTk
import fitz  # PyMuPDF
import threading
import os
import getpass
import pyperclip
import io

from config import *
from utils import save_to_word, save_to_excel, extract_norming_data, build_economic_rows_from_report
from ai_engine import AIEngine
from database import (
    add_drawing_version,
    cleanup_old_drawing_versions,
    drawing_has_versions,
    DIRECTORY_CATALOGS,
    get_directory_record,
    import_directory_records,
    init_admin_db,
    init_drawing_history_db,
    check_similar_nuances,
    get_preset_nuance_tags,
    list_directory_categories,
    list_directory_records,
    list_drawing_history,
    list_nuance_history,
    load_enterprise_settings_dict,
    rollback_last_import,
    save_drawing_analysis,
    save_drawing_nuances,
    save_directory_record,
    save_enterprise_settings_dict,
    soft_delete_directory_record,
)
from enterprise_settings import EnterpriseSettings, csv_text_to_settings_block
from gost_doc_generator import GostDocGenerator
from pipeline import run_drawing_analysis

# --- ДИЗАЙН (CLEAN LIGHT) ---
ctk.set_appearance_mode("Light")
ctk.set_default_color_theme("blue")

class SmartAnalyzerApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        
        self.title("ENGINEER PRO")
        self.geometry("1450x950")
        self.configure(fg_color=COLOR_BG)
        
        self.ai_engine = AIEngine()
        self.file_path = None
        self.processed_image = None
        self.active_image = None
        self.active_version_record = None
        self.current_role = CURRENT_USER_ROLE if CURRENT_USER_ROLE in (ROLE_ADMIN, ROLE_TECHNOLOGIST) else ROLE_TECHNOLOGIST
        self.enterprise_settings = EnterpriseSettings.from_dict(load_enterprise_settings_dict())
        self.zoom_level = 1.0
        self.pan_x = 0
        self.pan_y = 0
        self.last_mouse_x = 0
        self.last_mouse_y = 0

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        init_drawing_history_db()
        init_admin_db()
        cleanup_old_drawing_versions()

        # --- SIDEBAR ---
        self.sidebar = ctk.CTkFrame(self, width=280, corner_radius=0, fg_color=COLOR_SIDEBAR, border_width=1, border_color=COLOR_BORDER)
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        self.sidebar.grid_propagate(False)

        self.logo_label = ctk.CTkLabel(self.sidebar, text="SMART\nENGINEER", font=("Segoe UI", 26, "bold"), text_color=COLOR_ACCENT)
        self.logo_label.pack(pady=(50, 30))
        ctk.CTkLabel(
            self.sidebar,
            text=f"Роль: {self.current_role}",
            font=("Segoe UI", 12, "bold"),
            text_color="#6B7280",
        ).pack(pady=(0, 12))

        self.create_sidebar_btn("📂 Загрузить файл / PDF", self.load_file, "#F1F5F9", COLOR_TEXT, "#E2E8F0")
        self.create_sidebar_btn("🕘 История версий", self.open_version_history, "#F8FAFC", COLOR_TEXT, "#E2E8F0")
        self.create_sidebar_btn("🧠 Нюансы детали", self.open_detail_nuances, "#FFF7ED", "#9A3412", "#FFEDD5")
        self.create_sidebar_btn("🛡️ Администратор", self.open_admin_window, "#F8FAFC", COLOR_TEXT, "#E2E8F0")
        self.create_sidebar_btn("⚙️ Параметры предприятия", self.edit_enterprise_settings, "#F8FAFC", COLOR_TEXT, "#E2E8F0")
        self.btn_run = self.create_sidebar_btn("🚀 ЗАПУСТИТЬ АНАЛИЗ", self.start_analysis, COLOR_ACCENT, "white", "#1D4ED8")
        
        ctk.CTkLabel(self.sidebar, text="ЭКСПОРТ", font=("Segoe UI", 11, "bold"), text_color="#9CA3AF").pack(pady=(40, 5))
        self.create_sidebar_btn("📄 Отчет в Word", self.export_to_word, "#EFF6FF", "#1E40AF", "#DBEAFE")
        self.create_sidebar_btn("📊 Расчет в Excel", self.export_to_excel, "#ECFDF5", "#047857", "#D1FAE5")
        self.create_sidebar_btn("🛠️ Экспорт в ТД / ТК", self.export_to_td_tk, "#FFF7ED", "#9A3412", "#FFEDD5")
        self.create_sidebar_btn("📘 Комплект ЕСТД", self.export_gost_docs, "#E0F2FE", "#0369A1", "#BAE6FD")
        self.create_sidebar_btn("💰 Экспорт Норм", self.export_norming_card, "#F5F3FF", "#6D28D9", "#EDE9FE")

        self.btn_copy = ctk.CTkButton(self.sidebar, text="📋 Копировать текст", command=self.copy_all, 
                                      fg_color="transparent", border_width=1, border_color="#CBD5E1", 
                                      text_color="#6B7280", hover_color="#F1F5F9")
        self.btn_copy.pack(side="bottom", pady=30, padx=20, fill="x")

        # --- MAIN ---
        self.main_area = ctk.CTkFrame(self, fg_color="transparent")
        self.main_area.grid(row=0, column=1, sticky="nsew", padx=30, pady=30)

        self.header = ctk.CTkLabel(self.main_area, text="Анализ инженерной документации", font=("Segoe UI", 28, "bold"), text_color=COLOR_TEXT)
        self.header.pack(anchor="w")
        
        self.status_label = ctk.CTkLabel(self.main_area, text="Ожидание файла (PDF, PNG, JPG, TIF)...", font=("Segoe UI", 15), text_color="#6B7280")
        self.status_label.pack(anchor="w", pady=(0, 20))

        self.progress = ctk.CTkProgressBar(self.main_area, mode="indeterminate", height=4, progress_color=COLOR_ACCENT)
        self.progress.set(0)

        self.content = ctk.CTkFrame(self.main_area, fg_color="transparent")
        self.content.pack(fill="both", expand=True)

        # Превью
        self.card_left = ctk.CTkFrame(self.content, width=550, fg_color=COLOR_CARD, corner_radius=15, border_width=1, border_color=COLOR_BORDER)
        self.card_left.pack(side="left", fill="both", padx=(0, 20))
        
        self.img_container = tk.Canvas(self.card_left, bg=COLOR_CARD, highlightthickness=0)
        self.img_container.pack(fill="both", expand=True, padx=15, pady=15)
        
        self.img_label = ctk.CTkLabel(self.img_container, text="Предпросмотр чертежа", text_color="#9CA3AF")
        self.img_id = self.img_container.create_window(0, 0, window=self.img_label, anchor="nw")

        for widget in [self.img_container, self.img_label]:
            widget.bind("<MouseWheel>", self.on_zoom)
            widget.bind("<ButtonPress-3>", self.on_pan_start)
            widget.bind("<B3-Motion>", self.on_pan_move)
            widget.bind("<Motion>", self.on_magnifier_move)
            widget.bind("<Leave>", self.on_magnifier_leave)

        self.magnifier = tk.Toplevel(self)
        self.magnifier.withdraw()
        self.magnifier.overrideredirect(True)
        self.magnifier_canvas = tk.Canvas(self.magnifier, width=200, height=200, bg="white", highlightthickness=2, highlightbackground=COLOR_ACCENT)
        self.magnifier_canvas.pack()

        # Текст
        self.card_right = ctk.CTkFrame(self.content, fg_color=COLOR_CARD, corner_radius=15, border_width=1, border_color=COLOR_BORDER)
        self.card_right.pack(side="right", fill="both", expand=True)

        self.tabview = ctk.CTkTabview(self.card_right, fg_color="transparent")
        self.tabview.pack(fill="both", expand=True, padx=10, pady=10)
        self.tabview.add("РЕЗУЛЬТАТ")
        self.tabview.add("ТЕХНОЛОГИЯ")
        self.tabview.add("КОНТРОЛЬ ОТК")
        self.tabview.add("ГЛОССАРИЙ")
        self.tabview.add("ЛОГИ")

        self.final_text = ctk.CTkTextbox(self.tabview.tab("РЕЗУЛЬТАТ"), font=("Consolas", 14), fg_color="white", text_color="#374151", wrap="word", spacing2=3)
        self.final_text.pack(fill="both", expand=True)
        
        self.final_text.tag_config("error", foreground="#EF4444")
        self.final_text.tag_config("warning", foreground="#F59E0B")
        self.final_text.tag_config("critical", foreground="#B91C1C")
        self.final_text.tag_config("it6", background="#FEF3C7", foreground="#92400E")
        self.final_text.tag_config("dfr", foreground="#7C3AED")

        self.tech_text = ctk.CTkTextbox(self.tabview.tab("ТЕХНОЛОГИЯ"), font=("Consolas", 14), fg_color="white", text_color="#1E40AF", wrap="word")
        self.tech_text.pack(fill="both", expand=True)

        self.otk_text = ctk.CTkTextbox(self.tabview.tab("КОНТРОЛЬ ОТК"), font=("Consolas", 14), fg_color="#FFF7ED", text_color="#9A3412", wrap="word")
        self.otk_text.pack(fill="both", expand=True)

        self.glossary_text = ctk.CTkTextbox(self.tabview.tab("ГЛОССАРИЙ"), font=("Consolas", 13), fg_color="#F0F9FF", text_color="#0369A1")
        self.glossary_text.pack(fill="both", expand=True)

        self.log_text = ctk.CTkTextbox(self.tabview.tab("ЛОГИ"), font=("Consolas", 12), fg_color="#F9FAFB", text_color="#6B7280")
        self.log_text.pack(fill="both", expand=True)

    def create_sidebar_btn(self, text, command, bg, tc, hov):
        btn = ctk.CTkButton(self.sidebar, text=text, command=command, fg_color=bg, text_color=tc, hover_color=hov,
                            height=48, corner_radius=10, font=("Segoe UI", 14, "bold"), anchor="w")
        btn.pack(pady=7, padx=20, fill="x")
        return btn

    def edit_enterprise_settings(self):
        window = ctk.CTkToplevel(self)
        window.title("Параметры предприятия")
        window.geometry("560x720")
        window.transient(self)
        window.grab_set()

        container = ctk.CTkScrollableFrame(window, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=20, pady=20)

        ctk.CTkLabel(
            container,
            text="Исходные данные для расчета экономики и времени",
            font=("Segoe UI", 18, "bold"),
            text_color=COLOR_TEXT,
        ).pack(anchor="w", pady=(0, 6))
        ctk.CTkLabel(
            container,
            text="Заполните только то, что известно. Пустые поля ИИ пометит как допущения.",
            font=("Segoe UI", 12),
            text_color="#6B7280",
        ).pack(anchor="w", pady=(0, 14))

        entries = {}
        values = self.enterprise_settings.to_dict()

        def add_entry(key, label, placeholder=""):
            ctk.CTkLabel(container, text=label, font=("Segoe UI", 13, "bold"), text_color=COLOR_TEXT).pack(anchor="w")
            entry = ctk.CTkEntry(container, placeholder_text=placeholder)
            value = values.get(key)
            if value not in (None, ""):
                entry.insert(0, str(round(value, 2) if isinstance(value, float) else value))
            entry.pack(fill="x", pady=(4, 10))
            entries[key] = entry

        add_entry("employee_fot_per_month", "ФОТ сотрудника, руб/мес", "например 180000")
        add_entry("working_hours_per_month", "Рабочих часов в месяц", "например 168")
        add_entry("labor_cost_per_hour", "Нормо час, руб/час (если нужен вручную)", "например 1200")
        add_entry("default_material_price_per_kg", "Цена материала по умолчанию, руб/кг", "например 140")
        add_entry("tool_cost_per_part", "Инструмент на одну деталь, руб", "например 80")
        add_entry("consumables_cost_per_part", "Расходники и СОЖ на деталь, руб", "например 30")
        add_entry("overhead_percent", "Накладные расходы, %", "например 20")
        add_entry("batch_size", "Партия, шт", "например 100")

        ctk.CTkLabel(container, text="Закупочные цены материалов", font=("Segoe UI", 13, "bold"), text_color=COLOR_TEXT).pack(anchor="w")
        material_prices = ctk.CTkTextbox(container, height=90, fg_color="white", text_color=COLOR_TEXT)
        material_prices.insert("1.0", self.enterprise_settings.material_prices_text)
        material_prices.pack(fill="x", pady=(4, 10))

        ctk.CTkLabel(container, text="Своя база инструмента", font=("Segoe UI", 13, "bold"), text_color=COLOR_TEXT).pack(anchor="w")
        tool_database = ctk.CTkTextbox(container, height=110, fg_color="white", text_color=COLOR_TEXT)
        tool_database.insert("1.0", self.enterprise_settings.tool_database_text)
        tool_database.pack(fill="x", pady=(4, 14))

        def import_csv_to_textbox(target, label):
            path = tk.filedialog.askopenfilename(
                title=f"Импорт CSV: {label}",
                filetypes=[("CSV файлы", "*.csv"), ("Текстовые файлы", "*.txt"), ("Все файлы", "*.*")]
            )
            if not path:
                return
            try:
                with open(path, "r", encoding="utf-8-sig", newline="") as f:
                    parsed = csv_text_to_settings_block(f.read())
            except UnicodeDecodeError:
                with open(path, "r", encoding="cp1251", newline="") as f:
                    parsed = csv_text_to_settings_block(f.read())
            except Exception as e:
                messagebox.showerror("Ошибка CSV", f"Не удалось импортировать CSV: {e}")
                return
            if not parsed:
                messagebox.showwarning("CSV", "Файл пустой или не удалось разобрать строки.")
                return
            current = target.get("1.0", "end").strip()
            target.delete("1.0", "end")
            target.insert("1.0", (current + "\n" if current else "") + parsed)
            self.update_log(f"Импортирован CSV для блока: {label}")

        ctk.CTkButton(
            container,
            text="Импорт CSV цен материалов",
            command=lambda: import_csv_to_textbox(material_prices, "цены материалов"),
            fg_color="#ECFDF5",
            text_color="#047857",
            hover_color="#D1FAE5",
        ).pack(fill="x", pady=(0, 8))
        ctk.CTkButton(
            container,
            text="Импорт CSV базы инструмента",
            command=lambda: import_csv_to_textbox(tool_database, "база инструмента"),
            fg_color="#EFF6FF",
            text_color="#1E40AF",
            hover_color="#DBEAFE",
        ).pack(fill="x", pady=(0, 14))

        def save_settings():
            raw = {key: entry.get() for key, entry in entries.items()}
            raw["material_prices_text"] = material_prices.get("1.0", "end").strip()
            raw["tool_database_text"] = tool_database.get("1.0", "end").strip()
            self.enterprise_settings = EnterpriseSettings.from_dict(raw)
            try:
                save_enterprise_settings_dict(self.enterprise_settings.to_storage_dict())
            except Exception as e:
                messagebox.showerror("Сохранение", f"Не удалось записать в базу: {e}")
                return
            rate = self.enterprise_settings.effective_labor_cost_per_hour()
            self.update_log(f"Параметры предприятия сохранены в базу. Ставка труда: {rate:.2f} руб/час")
            window.destroy()

        ctk.CTkButton(
            container,
            text="Сохранить параметры",
            command=save_settings,
            fg_color=COLOR_ACCENT,
            hover_color="#1D4ED8",
        ).pack(fill="x", pady=(8, 0))

    def on_zoom(self, event):
        if not self.processed_image: return
        scale = 1.1 if event.delta > 0 else 0.9
        x_canvas = event.x_root - self.img_container.winfo_rootx()
        y_canvas = event.y_root - self.img_container.winfo_rooty()
        x_img = x_canvas - self.pan_x
        y_img = y_canvas - self.pan_y
        self.zoom_level *= scale
        self.pan_x = x_canvas - x_img * scale
        self.pan_y = y_canvas - y_img * scale
        self.update_image_display()

    def on_pan_start(self, event):
        self.last_mouse_x = event.x_root
        self.last_mouse_y = event.y_root

    def on_pan_move(self, event):
        if not self.processed_image: return
        dx = event.x_root - self.last_mouse_x
        dy = event.y_root - self.last_mouse_y
        self.pan_x += dx
        self.pan_y += dy
        self.last_mouse_x = event.x_root
        self.last_mouse_y = event.y_root
        self.update_image_display()

    def on_magnifier_move(self, event):
        if not self.processed_image: return
        self.magnifier.deiconify()
        self.magnifier.geometry(f"+{event.x_root + 20}+{event.y_root + 20}")
        x_canvas = event.x_root - self.img_container.winfo_rootx()
        y_canvas = event.y_root - self.img_container.winfo_rooty()
        x_img_scaled = x_canvas - self.pan_x
        y_img_scaled = y_canvas - self.pan_y
        scale_factor = self.processed_image.width / (500 * self.zoom_level)
        orig_x = x_img_scaled * scale_factor
        orig_y = y_img_scaled * scale_factor
        # Размер области для захвата (увеличиваем, чтобы уменьшить кратность зума)
        # Было 80 (зум x2.5), теперь 120 (зум x1.6)
        # Чем БОЛЬШЕ crop_size, тем МЕНЬШЕ приближение в окне 200x200
        crop_size = 120 
        left = max(0, min(orig_x - crop_size // 2, self.processed_image.width - crop_size))
        top = max(0, min(orig_y - crop_size // 2, self.processed_image.height - crop_size))
        try:
            crop_img = self.processed_image.crop((int(left), int(top), int(left + crop_size), int(top + crop_size)))
            zoom_img = crop_img.resize((200, 200), Image.Resampling.LANCZOS)
            self.tk_mag_photo = ImageTk.PhotoImage(zoom_img)
            self.magnifier_canvas.delete("all")
            self.magnifier_canvas.create_image(0, 0, anchor="nw", image=self.tk_mag_photo)
            self.magnifier_canvas.create_line(100, 90, 100, 110, fill=COLOR_ACCENT, width=2)
            self.magnifier_canvas.create_line(90, 100, 110, 100, fill=COLOR_ACCENT, width=2)
        except Exception as e:
            self.update_log(f"Ошибка лупы: {e}")

    def on_magnifier_leave(self, event):
        self.magnifier.withdraw()

    def update_image_display(self):
        if not self.processed_image: return
        aspect = self.processed_image.height / self.processed_image.width
        new_w = int(500 * self.zoom_level)
        new_h = int(new_w * aspect)
        self.tk_img = ctk.CTkImage(light_image=self.processed_image, dark_image=self.processed_image, size=(new_w, new_h))
        self.img_label.configure(image=self.tk_img, text="")
        self.img_container.coords(self.img_id, self.pan_x, self.pan_y)

    def load_image_from_path(self, path):
        if path.lower().endswith(".pdf"):
            doc = fitz.open(path)
            page = doc.load_page(0)
            pix = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5))
            image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
            doc.close()
            return image
        return Image.open(path).convert("RGB")

    def set_preview_image(self, image):
        self.processed_image = image
        self.zoom_level = 1.0
        self.pan_x = 0
        self.pan_y = 0
        self.update_image_display()

    def activate_version_record(self, record, status_prefix="Активная версия"):
        if not record:
            return
        image = self.load_image_from_path(record["file_path"])
        self.set_preview_image(image)
        self.active_image = image
        self.active_version_record = record
        self.file_path = record["file_path"]
        self.status_label.configure(
            text=f"{status_prefix}: {record['filename']} v{record['version_number']}",
            text_color=COLOR_TEXT,
        )
        self.show_similar_nuance_warning(record)

    def show_similar_nuance_warning(self, record):
        tags = []
        try:
            import json

            tags = json.loads(record.get("tags_json") or "[]")
        except Exception:
            tags = []
        matches = check_similar_nuances(
            record.get("filename", ""),
            tags=tags,
            exclude_id=record.get("id"),
        )
        if not matches:
            return
        text = matches[0]["nuances"]
        msg = f"⚠️ Внимание! Аналогичные детали имели нюанс: {text}"
        self.update_log(msg)
        messagebox.showwarning("Инженерный опыт", msg)

    def clear_analysis_outputs(self):
        self.final_text.delete("1.0", "end")
        self.tech_text.delete("1.0", "end")
        self.otk_text.delete("1.0", "end")
        self.glossary_text.delete("1.0", "end")

    def render_analysis_output(self, out):
        self.clear_analysis_outputs()
        for msg, tag in out.get("validation_messages", []):
            self.final_text.insert("end", msg, tag)
        if out.get("validation_messages"):
            self.final_text.insert("end", "\n" + "-" * 50 + "\n\n")

        body_lines = out.get("body_lines") or []
        if body_lines:
            for row in body_lines:
                t = row["tag"] if row.get("tag") else None
                self.final_text.insert("end", row.get("text", ""), t)
        else:
            self.final_text.insert("end", out.get("result_text") or out.get("final_clean") or "")

        self.tech_text.insert("end", out.get("tech_text", ""))
        self.otk_text.insert("end", out.get("otk_text", ""))
        self.glossary_text.insert("end", out.get("glossary_text", ""))

    def render_saved_analysis(self, record):
        if not record or not (record.get("result_text") or record.get("final_clean")):
            self.clear_analysis_outputs()
            return False
        self.render_analysis_output(
            {
                "result_text": record.get("result_text") or record.get("final_clean") or "",
                "final_clean": record.get("final_clean") or "",
                "tech_text": record.get("tech_text") or "",
                "otk_text": record.get("otk_text") or "",
                "glossary_text": record.get("glossary_text") or "",
                "validation_messages": [],
                "body_lines": [],
            }
        )
        return True

    def load_file(self):
        file_types = [("Инженерные файлы", "*.pdf *.png *.jpg *.jpeg *.tif *.tiff"), ("Все файлы", "*.*")]
        selected_path = tk.filedialog.askopenfilename(filetypes=file_types)
        if selected_path:
            try:
                filename = os.path.basename(selected_path)
                if drawing_has_versions(filename):
                    create_new = messagebox.askyesno(
                        "Новая версия",
                        "Этот чертеж уже загружался. Создать новую версию?",
                    )
                    if not create_new:
                        self.update_log("Загрузка отменена: новая версия не создана.")
                        return
                comment = simpledialog.askstring(
                    "Комментарий к версии",
                    "Комментарий к версии (можно оставить пустым):",
                    parent=self,
                ) or ""
                user_name = getpass.getuser()
                record = add_drawing_version(selected_path, user_name=user_name, comment=comment)
                self.activate_version_record(record, "Загружен")
                self.update_log(
                    f"Сохранена версия: {record['filename']} v{record['version_number']} -> {record['file_path']}"
                )
            except Exception as e:
                messagebox.showerror("Ошибка", f"Не удалось открыть файл: {e}")

    def open_version_history(self):
        window = ctk.CTkToplevel(self)
        window.title("История версий чертежей")
        window.geometry("980x560")
        window.transient(self)

        header = ctk.CTkLabel(
            window,
            text="История версий чертежей",
            font=("Segoe UI", 20, "bold"),
            text_color=COLOR_TEXT,
        )
        header.pack(anchor="w", padx=20, pady=(18, 8))

        frame = ctk.CTkFrame(window, fg_color="white", border_width=1, border_color=COLOR_BORDER)
        frame.pack(fill="both", expand=True, padx=20, pady=(0, 12))

        columns = ("date", "filename", "version", "analysis", "user", "comment", "path")
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=16)
        tree.heading("date", text="Дата", command=lambda: render_rows(toggle_sort=True))
        tree.heading("filename", text="Файл")
        tree.heading("version", text="Версия")
        tree.heading("analysis", text="ИИ отчет")
        tree.heading("user", text="Пользователь")
        tree.heading("comment", text="Комментарий")
        tree.heading("path", text="Путь")
        tree.column("date", width=145, anchor="w")
        tree.column("filename", width=165, anchor="w")
        tree.column("version", width=70, anchor="center")
        tree.column("analysis", width=130, anchor="w")
        tree.column("user", width=105, anchor="w")
        tree.column("comment", width=170, anchor="w")
        tree.column("path", width=220, anchor="w")

        scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        state = {"sort_reverse": True, "records": {}}

        def render_rows(toggle_sort=False):
            if toggle_sort:
                state["sort_reverse"] = not state["sort_reverse"]
            for item in tree.get_children():
                tree.delete(item)
            rows = list_drawing_history()
            rows.sort(key=lambda row: row.get("upload_date", ""), reverse=state["sort_reverse"])
            state["records"] = {}
            for row in rows:
                iid = str(row["id"])
                state["records"][iid] = row
                tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        row.get("upload_date", ""),
                        row.get("filename", ""),
                        f"v{row.get('version_number', '')}",
                        row.get("analysis_date", "") or "нет отчета",
                        row.get("user_name", ""),
                        row.get("comment", ""),
                        row.get("file_path", ""),
                    ),
                )

        def selected_record():
            selection = tree.selection()
            if not selection:
                messagebox.showwarning("История", "Выберите версию чертежа.")
                return None
            return state["records"].get(selection[0])

        def preview_selected():
            record = selected_record()
            if not record:
                return
            try:
                image = self.load_image_from_path(record["file_path"])
                self.set_preview_image(image)
                has_report = self.render_saved_analysis(record)
                self.status_label.configure(
                    text=(
                        f"Просмотр: {record['filename']} v{record['version_number']} "
                        f"({'отчет ИИ загружен' if has_report else 'отчет ИИ еще не сохранен'})"
                    ),
                    text_color="#6B7280",
                )
                self.update_log(f"Открыта для просмотра версия: {record['filename']} v{record['version_number']}")
            except Exception as e:
                messagebox.showerror("История", f"Не удалось открыть версию: {e}")

        def restore_selected():
            record = selected_record()
            if not record:
                return
            try:
                self.activate_version_record(record, "Восстановлена активная версия")
                has_report = self.render_saved_analysis(record)
                if not has_report:
                    messagebox.showinfo(
                        "История",
                        "Версия восстановлена, но сохраненного ИИ-отчета для нее нет. Запустите анализ.",
                    )
                self.update_log(f"Активная версия восстановлена: {record['filename']} v{record['version_number']}")
                window.destroy()
            except Exception as e:
                messagebox.showerror("История", f"Не удалось восстановить версию: {e}")

        buttons = ctk.CTkFrame(window, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(0, 18))
        ctk.CTkButton(buttons, text="Просмотреть", command=preview_selected, fg_color="#EFF6FF", text_color="#1E40AF", hover_color="#DBEAFE").pack(side="left", padx=(0, 8))
        ctk.CTkButton(buttons, text="Восстановить", command=restore_selected, fg_color=COLOR_ACCENT, hover_color="#1D4ED8").pack(side="left", padx=(0, 8))
        ctk.CTkButton(buttons, text="Обновить", command=render_rows, fg_color="#F1F5F9", text_color=COLOR_TEXT, hover_color="#E2E8F0").pack(side="left")

        render_rows()

    def open_detail_nuances(self):
        if not self.active_version_record:
            messagebox.showwarning("Нюансы детали", "Сначала загрузите чертеж или восстановите версию из истории.")
            return

        import json

        record = self.active_version_record
        saved_tags = set()
        try:
            saved_tags = set(json.loads(record.get("tags_json") or "[]"))
        except Exception:
            saved_tags = set()

        window = ctk.CTkToplevel(self)
        window.title("Нюансы детали")
        window.geometry("760x760")
        window.transient(self)

        container = ctk.CTkScrollableFrame(window, fg_color="transparent")
        container.pack(fill="both", expand=True, padx=20, pady=20)

        ctk.CTkLabel(
            container,
            text=f"Нюансы: {record['filename']} v{record['version_number']}",
            font=("Segoe UI", 20, "bold"),
            text_color=COLOR_TEXT,
        ).pack(anchor="w", pady=(0, 8))

        ctk.CTkLabel(
            container,
            text="Особенности/Нюансы",
            font=("Segoe UI", 13, "bold"),
            text_color=COLOR_TEXT,
        ).pack(anchor="w")
        nuances_text = ctk.CTkTextbox(container, height=140, fg_color="white", text_color=COLOR_TEXT, wrap="word")
        nuances_text.insert("1.0", record.get("nuances") or "")
        nuances_text.pack(fill="x", pady=(4, 14))

        ctk.CTkLabel(
            container,
            text="Теги риска",
            font=("Segoe UI", 13, "bold"),
            text_color=COLOR_TEXT,
        ).pack(anchor="w")
        tags_frame = ctk.CTkFrame(container, fg_color="white", border_width=1, border_color=COLOR_BORDER)
        tags_frame.pack(fill="x", pady=(4, 14))

        tag_vars = {}
        preset = get_preset_nuance_tags()
        for idx, item in enumerate(preset):
            tag = item["tag"]
            var = tk.IntVar(value=1 if tag in saved_tags else 0)
            cb = ctk.CTkCheckBox(tags_frame, text=tag, variable=var)
            cb.grid(row=idx // 2, column=idx % 2, sticky="w", padx=12, pady=5)
            tag_vars[tag] = var

        ctk.CTkLabel(
            container,
            text="База типовых нюансов",
            font=("Segoe UI", 13, "bold"),
            text_color=COLOR_TEXT,
        ).pack(anchor="w")
        preset_text = ctk.CTkTextbox(container, height=160, fg_color="#FFF7ED", text_color="#7C2D12", wrap="word")
        preset_text.insert("1.0", "\n".join(f"{item['tag']}: {item['text']}" for item in preset))
        preset_text.configure(state="disabled")
        preset_text.pack(fill="x", pady=(4, 14))

        history_rows = list_nuance_history(record["id"])
        history_text = ctk.CTkTextbox(container, height=110, fg_color="#F8FAFC", text_color="#475569", wrap="word")
        if history_rows:
            history_text.insert(
                "1.0",
                "\n".join(
                    f"{row['changed_at']} | {row.get('user_name') or ''} | {row.get('new_nuances') or ''}"
                    for row in history_rows[:10]
                ),
            )
        else:
            history_text.insert("1.0", "Истории правок пока нет.")
        history_text.configure(state="disabled")
        history_text.pack(fill="x", pady=(0, 14))

        def save_experience():
            selected_tags = [tag for tag, var in tag_vars.items() if var.get()]
            try:
                self.active_version_record = save_drawing_nuances(
                    record["id"],
                    nuances_text.get("1.0", "end").strip(),
                    selected_tags,
                    user_name=getpass.getuser(),
                )
                self.update_log(
                    f"Сохранен опыт по детали: {self.active_version_record['filename']} "
                    f"v{self.active_version_record['version_number']}"
                )
                messagebox.showinfo("Нюансы детали", "Опыт сохранен в базе.")
                window.destroy()
            except Exception as e:
                messagebox.showerror("Нюансы детали", f"Не удалось сохранить опыт: {e}")

        ctk.CTkButton(
            container,
            text="Сохранить опыт",
            command=save_experience,
            fg_color="#EA580C",
            hover_color="#C2410C",
        ).pack(fill="x")

    def is_admin(self):
        return self.current_role == ROLE_ADMIN

    def open_admin_window(self):
        window = ctk.CTkToplevel(self)
        window.title("Администратор справочников")
        window.geometry("1120x680")
        window.transient(self)

        can_edit = self.is_admin()
        user_name = getpass.getuser()
        state = {"records": {}, "catalog": DIRECTORY_CATALOGS[0]}

        top = ctk.CTkFrame(window, fg_color="transparent")
        top.pack(fill="x", padx=20, pady=(18, 8))
        ctk.CTkLabel(
            top,
            text="Администратор справочников",
            font=("Segoe UI", 22, "bold"),
            text_color=COLOR_TEXT,
        ).pack(side="left")
        ctk.CTkLabel(
            top,
            text=f"Роль: {self.current_role} ({'редактирование доступно' if can_edit else 'только просмотр'})",
            font=("Segoe UI", 12, "bold"),
            text_color="#047857" if can_edit else "#9A3412",
        ).pack(side="right")

        controls = ctk.CTkFrame(window, fg_color="transparent")
        controls.pack(fill="x", padx=20, pady=(0, 10))

        catalog_combo = ctk.CTkComboBox(controls, values=DIRECTORY_CATALOGS, width=180)
        catalog_combo.set(state["catalog"])
        catalog_combo.pack(side="left", padx=(0, 8))

        search_entry = ctk.CTkEntry(controls, placeholder_text="Поиск по ключу, описанию или категории", width=300)
        search_entry.pack(side="left", padx=(0, 8))

        category_combo = ctk.CTkComboBox(controls, values=["Все"], width=220)
        category_combo.set("Все")
        category_combo.pack(side="left", padx=(0, 8))

        table_frame = ctk.CTkFrame(window, fg_color="white", border_width=1, border_color=COLOR_BORDER)
        table_frame.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        columns = ("id", "category", "key", "value", "price", "updated")
        tree = ttk.Treeview(table_frame, columns=columns, show="headings", height=18)
        tree.heading("id", text="ID")
        tree.heading("category", text="Категория")
        tree.heading("key", text="Ключ")
        tree.heading("value", text="Описание / значение")
        tree.heading("price", text="Цена")
        tree.heading("updated", text="Обновлено")
        tree.column("id", width=55, anchor="center")
        tree.column("category", width=170, anchor="w")
        tree.column("key", width=220, anchor="w")
        tree.column("value", width=380, anchor="w")
        tree.column("price", width=90, anchor="e")
        tree.column("updated", width=145, anchor="w")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scrollbar.set)
        tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        def selected_record():
            selection = tree.selection()
            if not selection:
                messagebox.showwarning("Администратор", "Выберите запись справочника.")
                return None
            return state["records"].get(selection[0])

        def refresh_categories():
            categories = ["Все"] + list_directory_categories(state["catalog"])
            category_combo.configure(values=categories)
            if category_combo.get() not in categories:
                category_combo.set("Все")

        def refresh_records():
            state["catalog"] = catalog_combo.get()
            refresh_categories()
            for item in tree.get_children():
                tree.delete(item)
            category = "" if category_combo.get() == "Все" else category_combo.get()
            records = list_directory_records(
                state["catalog"],
                search=search_entry.get().strip(),
                category=category,
            )
            state["records"] = {}
            for record in records:
                iid = str(record["id"])
                state["records"][iid] = record
                tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        record["id"],
                        record.get("category", ""),
                        record.get("record_key", ""),
                        record.get("record_value", ""),
                        "" if record.get("price") is None else record.get("price"),
                        record.get("updated_at", ""),
                    ),
                )

        def open_record_dialog(record=None):
            record = record or {}
            dialog = ctk.CTkToplevel(window)
            dialog.title("Запись справочника" if can_edit else "Просмотр записи")
            dialog.geometry("560x520")
            dialog.transient(window)
            dialog.grab_set()

            body = ctk.CTkFrame(dialog, fg_color="transparent")
            body.pack(fill="both", expand=True, padx=20, pady=20)

            def add_field(label, value="", placeholder=""):
                ctk.CTkLabel(body, text=label, font=("Segoe UI", 13, "bold"), text_color=COLOR_TEXT).pack(anchor="w")
                entry = ctk.CTkEntry(body, placeholder_text=placeholder)
                entry.insert(0, "" if value is None else str(value))
                entry.pack(fill="x", pady=(4, 10))
                if not can_edit:
                    entry.configure(state="disabled")
                return entry

            category_entry = add_field("Категория", record.get("category", ""))
            key_entry = add_field("Ключ / наименование", record.get("record_key", ""))
            price_entry = add_field("Цена (число, необязательно)", record.get("price", ""))
            ctk.CTkLabel(body, text="Описание / значение", font=("Segoe UI", 13, "bold"), text_color=COLOR_TEXT).pack(anchor="w")
            value_text = ctk.CTkTextbox(body, height=150, fg_color="white", text_color=COLOR_TEXT)
            value_text.insert("1.0", record.get("record_value", "") or "")
            value_text.pack(fill="both", expand=True, pady=(4, 12))
            if not can_edit:
                value_text.configure(state="disabled")

            def save_record():
                try:
                    save_directory_record(
                        catalog=state["catalog"],
                        category=category_entry.get(),
                        record_key=key_entry.get(),
                        record_value=value_text.get("1.0", "end").strip(),
                        price=price_entry.get(),
                        user_name=user_name,
                        role=self.current_role,
                        record_id=record.get("id"),
                    )
                    self.update_log(f"Справочник обновлен: {state['catalog']} / {key_entry.get()}")
                    refresh_records()
                    dialog.destroy()
                except Exception as e:
                    messagebox.showerror("Администратор", str(e))

            if can_edit:
                ctk.CTkButton(body, text="Сохранить", command=save_record, fg_color=COLOR_ACCENT, hover_color="#1D4ED8").pack(fill="x")
            else:
                ctk.CTkButton(body, text="Закрыть", command=dialog.destroy, fg_color="#F1F5F9", text_color=COLOR_TEXT, hover_color="#E2E8F0").pack(fill="x")

        def edit_selected():
            record = selected_record()
            if record:
                open_record_dialog(get_directory_record(record["id"]))

        def delete_selected():
            if not can_edit:
                return
            record = selected_record()
            if not record:
                return
            if not messagebox.askyesno("Администратор", f"Удалить запись '{record['record_key']}'?"):
                return
            soft_delete_directory_record(record["id"], user_name=user_name, role=self.current_role)
            self.update_log(f"Справочник: мягко удалена запись {record['record_key']}")
            refresh_records()

        def import_file():
            if not can_edit:
                return
            path = tk.filedialog.askopenfilename(
                title="Импорт справочника",
                filetypes=[("Excel/CSV", "*.xlsx *.xls *.csv"), ("Все файлы", "*.*")],
            )
            if not path:
                return
            try:
                result = import_directory_records(path, state["catalog"], user_name=user_name, role=self.current_role)
                msg = f"Импортировано: {result['imported']}. Batch: {result['batch_id']}"
                if result["errors"]:
                    msg += f"\nОшибки: {len(result['errors'])}\n" + "\n".join(result["errors"][:8])
                messagebox.showinfo("Импорт справочника", msg)
                self.update_log(msg.replace("\n", " | "))
                refresh_records()
            except Exception as e:
                messagebox.showerror("Импорт справочника", str(e))

        def rollback_import():
            if not can_edit:
                return
            if not messagebox.askyesno("Откат импорта", "Откатить последний импорт справочников?"):
                return
            result = rollback_last_import(user_name=user_name, role=self.current_role)
            messagebox.showinfo(
                "Откат импорта",
                f"Откат выполнен. Batch: {result.get('batch_id')}. Записей: {result.get('rolled_back')}",
            )
            self.update_log(f"Откат импорта {result.get('batch_id')}: {result.get('rolled_back')} записей")
            refresh_records()

        buttons = ctk.CTkFrame(window, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(0, 18))
        ctk.CTkButton(buttons, text="Найти / обновить", command=refresh_records, fg_color="#F1F5F9", text_color=COLOR_TEXT, hover_color="#E2E8F0").pack(side="left", padx=(0, 8))
        ctk.CTkButton(buttons, text="Просмотр / редактирование", command=edit_selected, fg_color="#EFF6FF", text_color="#1E40AF", hover_color="#DBEAFE").pack(side="left", padx=(0, 8))
        add_btn = ctk.CTkButton(buttons, text="Добавить", command=lambda: open_record_dialog({}), fg_color=COLOR_ACCENT, hover_color="#1D4ED8")
        import_btn = ctk.CTkButton(buttons, text="Импорт из Excel/CSV", command=import_file, fg_color="#ECFDF5", text_color="#047857", hover_color="#D1FAE5")
        delete_btn = ctk.CTkButton(buttons, text="Удалить", command=delete_selected, fg_color="#FEE2E2", text_color="#B91C1C", hover_color="#FECACA")
        rollback_btn = ctk.CTkButton(buttons, text="Откатить последний импорт", command=rollback_import, fg_color="#FFF7ED", text_color="#9A3412", hover_color="#FFEDD5")
        for btn in (add_btn, import_btn, delete_btn, rollback_btn):
            btn.pack(side="left", padx=(0, 8))
            if not can_edit:
                btn.configure(state="disabled")

        def on_catalog_change(_value=None):
            category_combo.set("Все")
            refresh_records()

        catalog_combo.configure(command=on_catalog_change)
        category_combo.configure(command=lambda _value=None: refresh_records())
        search_entry.bind("<Return>", lambda _event: refresh_records())
        tree.bind("<Double-1>", lambda _event: edit_selected())
        refresh_records()

    def update_log(self, msg):
        self.log_text.insert("end", f"> {msg}\n")
        self.log_text.see("end")

    def copy_all(self):
        pyperclip.copy(self.final_text.get("1.0", "end"))

    def export_to_word(self):
        content = self.final_text.get("1.0", "end").strip()
        if content:
            path = tk.filedialog.asksaveasfilename(defaultextension=".docx")
            if path:
                save_to_word(content, self.processed_image, 'ТЕХНИЧЕСКИЙ ОТЧЕТ ПО ЧЕРТЕЖУ', path)
                os.startfile(path)

    def export_to_excel(self):
        content = self.final_text.get("1.0", "end").strip()
        if not content:
            return
        data = build_economic_rows_from_report(content)
        if data:
            path = tk.filedialog.asksaveasfilename(defaultextension=".xlsx", initialfile="Calculation_Results.xlsx")
            if path:
                save_to_excel(data, path)
                os.startfile(path)

    def export_to_td_tk(self):
        content = self.tech_text.get("1.0", "end").strip()
        if len(content) < 10:
            messagebox.showwarning("Ошибка", "Сначала запустите анализ, данных нет")
            return
        path = tk.filedialog.asksaveasfilename(defaultextension=".docx", initialfile="Tech_Card.docx")
        if path:
            save_to_word(content, self.processed_image, 'ТЕХНОЛОГИЧЕСКАЯ КАРТА (ТК)', path)
            os.startfile(path)

    def export_gost_docs(self):
        content = self.final_text.get("1.0", "end").strip()
        if len(content) < 10:
            messagebox.showwarning("ЕСТД", "Сначала запустите анализ или восстановите сохраненный отчет.")
            return
        technologist = simpledialog.askstring(
            "ЕСТД",
            "Разработал (технолог):",
            initialvalue=getpass.getuser(),
            parent=self,
        ) or getpass.getuser()
        norm_controller = simpledialog.askstring(
            "ЕСТД",
            "Проверил (нормоконтролер):",
            initialvalue="Нормоконтролер",
            parent=self,
        ) or "Нормоконтролер"
        path = tk.filedialog.asksaveasfilename(
            defaultextension=".docx",
            initialfile="ESTD_Комплект_МК_ОК.docx",
            filetypes=[("Word DOCX", "*.docx")],
        )
        if not path:
            return
        try:
            generator = GostDocGenerator.from_report(
                content,
                self.active_image or self.processed_image,
                technologist=technologist,
                norm_controller=norm_controller,
                enterprise_settings=self.enterprise_settings,
            )
            generator.save_docx(path)
            self.update_log(f"Комплект ЕСТД сохранен: {path}")
            if messagebox.askyesno("ЕСТД", "DOCX сформирован. Сохранить копию в PDF?"):
                try:
                    pdf_path = generator.save_pdf(path)
                    self.update_log(f"PDF ЕСТД сохранен: {pdf_path}")
                except Exception as pdf_error:
                    messagebox.showwarning("ЕСТД PDF", str(pdf_error))
            os.startfile(path)
        except Exception as e:
            messagebox.showerror("ЕСТД", f"Не удалось сформировать комплект: {e}")

    def export_norming_card(self):
        content = self.final_text.get("1.0", "end").strip()
        norm_data = extract_norming_data(content, self.enterprise_settings)
        if norm_data:
            path = tk.filedialog.asksaveasfilename(defaultextension=".xlsx", initialfile="Norming_Card.xlsx")
            if path:
                save_to_excel(norm_data, path)
                os.startfile(path)
        else:
            messagebox.showwarning("Внимание", "Данные по нормированию не найдены.")

    def start_analysis(self):
        if not self.active_image:
            messagebox.showwarning("Внимание", "Сначала загрузите чертеж или восстановите версию из истории.")
            return
        self.clear_analysis_outputs()
        self.btn_run.configure(state="disabled", text="⌛ В процессе...")
        self.progress.pack(fill="x", pady=(0, 10))
        self.progress.start()
        threading.Thread(target=self.run_pipeline).start()

    def run_pipeline(self):
        try:
            out = run_drawing_analysis(self.ai_engine, self.active_image, self.enterprise_settings)
            if self.active_version_record:
                self.active_version_record = save_drawing_analysis(self.active_version_record["id"], out)
                self.update_log(
                    f"ИИ отчет сохранен в истории: "
                    f"{self.active_version_record['filename']} v{self.active_version_record['version_number']}"
                )

            self.render_analysis_output(out)

            api = out.get("api_usage") or {}
            summary = api.get("summary_ru", "")
            if summary:
                self.update_log(f"Расход API: {summary}")
            self.status_label.configure(text="✅ Анализ завершен", text_color="#059669")
        except Exception as e:
            err = str(e)
            self.update_log(f"Критическая ошибка: {err}")
            short = err if len(err) <= 120 else err[:117] + "…"
            self.status_label.configure(text=f"Сбой ИИ: {short}", text_color="#EF4444")
        finally:
            self.progress.stop()
            self.progress.pack_forget()
            self.btn_run.configure(state="normal", text="🚀 ЗАПУСТИТЬ АНАЛИЗ", fg_color=COLOR_ACCENT)

if __name__ == "__main__":
    app = SmartAnalyzerApp()
    app.mainloop()
