(function () {
  const $ = (id) => document.getElementById(id);

  const fileInput = $("fileInput");
  const btnAnalyze = $("btnAnalyze");
  const btnWord = $("btnWord");
  const btnExcel = $("btnExcel");
  const btnTdTk = $("btnTdTk");
  const btnNorm = $("btnNorm");
  const btnCopy = $("btnCopy");
  const statusEl = $("status");
  const progress = $("progress");
  const previewWrap = $("previewWrap");
  const previewPlaceholder = previewWrap.querySelector(".preview-placeholder");
  const previewImg = $("previewImg");
  const outResult = $("outResult");
  const outTech = $("outTech");
  const outOtk = $("outOtk");
  const outGlossary = $("outGlossary");
  const outEconomics = $("outEconomics");
  const outLogs = $("outLogs");
  const materialCsvInput = $("materialCsvInput");
  const toolCsvInput = $("toolCsvInput");
  const enterpriseFields = {
    employee_fot_per_month: $("employeeFot"),
    working_hours_per_month: $("workingHours"),
    labor_cost_per_hour: $("laborRate"),
    default_material_price_per_kg: $("materialDefaultPrice"),
    tool_cost_per_part: $("toolCost"),
    consumables_cost_per_part: $("consumablesCost"),
    overhead_percent: $("overheadPercent"),
    batch_size: $("batchSize"),
    material_prices_text: $("materialPrices"),
    tool_database_text: $("toolDatabase"),
  };

  /** @type {null | { result_plain: string, final_clean: string, preview_png_base64: string, tech: string }} */
  let lastData = null;
  let previewScale = 1;
  const PLACEHOLDER_DEFAULT = "Предпросмотр чертежа";

  function fileExt(name) {
    const i = name.lastIndexOf(".");
    return i === -1 ? "" : name.slice(i + 1).toLowerCase();
  }

  function log(msg) {
    outLogs.textContent += `> ${msg}\n`;
    outLogs.scrollTop = outLogs.scrollHeight;
  }

  function getBackendApiKey() {
    return (localStorage.getItem("BACKEND_API_KEY") || "").trim();
  }

  function ensureBackendApiKey() {
    let key = getBackendApiKey();
    if (key) return key;
    key = (window.prompt("Введите BACKEND API KEY для защищенных операций:", "") || "").trim();
    if (key) {
      localStorage.setItem("BACKEND_API_KEY", key);
      log("API key сохранен в localStorage браузера");
      return key;
    }
    return "";
  }

  function buildAuthHeaders(baseHeaders) {
    const headers = { ...(baseHeaders || {}) };
    const key = getBackendApiKey();
    if (key) headers["x-api-key"] = key;
    return headers;
  }

  function setBusy(busy) {
    btnAnalyze.disabled = busy || !fileInput.files?.length;
    if (busy) {
      progress.classList.remove("hidden");
      btnAnalyze.textContent = "⌛ В процессе...";
    } else {
      progress.classList.add("hidden");
      btnAnalyze.textContent = "🚀 ЗАПУСТИТЬ АНАЛИЗ";
    }
  }

  function renderResult(validation, bodyLines) {
    outResult.textContent = "";
    const frag = document.createDocumentFragment();
    for (const v of validation) {
      const span = document.createElement("span");
      span.className = `tag-${v.tag || "default"}`;
      span.textContent = v.text;
      frag.appendChild(span);
    }
    if (validation.length) {
      frag.appendChild(document.createTextNode("\n" + "-".repeat(50) + "\n\n"));
    }
    for (const row of bodyLines) {
      const span = document.createElement("span");
      if (row.tag) span.className = `tag-${row.tag}`;
      span.textContent = row.text;
      frag.appendChild(span);
    }
    outResult.appendChild(frag);
  }

  function setPreviewScale(s) {
    previewScale = Math.min(4, Math.max(0.25, s));
    previewImg.style.transform = previewScale === 1 ? "" : `scale(${previewScale})`;
  }

  function clearOutputs() {
    outResult.textContent = "";
    outTech.textContent = "";
    outOtk.textContent = "";
    outGlossary.textContent = "";
    outEconomics.textContent = "";
    lastData = null;
    setPreviewScale(1);
  }

  function collectEnterpriseSettings() {
    const settings = {};
    for (const [key, el] of Object.entries(enterpriseFields)) {
      const value = (el?.value || "").trim();
      if (value) settings[key] = value;
    }
    return settings;
  }

  function parseCsvToSettingsBlock(raw) {
    const text = (raw || "").trim();
    if (!text) return "";
    const delimiter = text.includes(";") ? ";" : text.includes("\t") ? "\t" : ",";
    const rows = text
      .split(/\r?\n/)
      .map((line) => line.split(delimiter).map((cell) => cell.trim().replace(/^"|"$/g, "")).filter(Boolean))
      .filter((row) => row.length);
    if (!rows.length) return "";
    const header = rows[0];
    const hasHeader = header.some((cell) => Number.isNaN(Number(cell.replace(",", "."))));
    const dataRows = hasHeader ? rows.slice(1) : rows;
    return dataRows
      .map((row) => {
        if (hasHeader && row.length === header.length) {
          return row.map((value, i) => `${header[i]}: ${value}`).join("; ");
        }
        return row.join("; ");
      })
      .join("\n");
  }

  function importCsvToTextarea(input, textarea, label) {
    input?.addEventListener("change", async () => {
      const file = input.files?.[0];
      if (!file) return;
      try {
        const parsed = parseCsvToSettingsBlock(await file.text());
        if (!parsed) {
          log(`CSV ${label}: файл пустой или не разобран`);
          return;
        }
        textarea.value = [textarea.value.trim(), parsed].filter(Boolean).join("\n");
        log(`CSV импортирован: ${label}`);
      } catch (e) {
        log(`CSV ${label}: ${e}`);
      } finally {
        input.value = "";
      }
    });
  }

  importCsvToTextarea(materialCsvInput, enterpriseFields.material_prices_text, "цены материалов");
  importCsvToTextarea(toolCsvInput, enterpriseFields.tool_database_text, "база инструмента");

  async function loadPreviewFromServer(file) {
    previewPlaceholder.textContent = "Формируем превью…";
    previewPlaceholder.classList.remove("hidden");
    previewImg.classList.add("hidden");
    previewImg.removeAttribute("src");
    try {
      const fd = new FormData();
      fd.append("file", file);
      const res = await fetch("/api/preview", { method: "POST", body: fd });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const msg =
          typeof data.detail === "string" ? data.detail : data.detail ? JSON.stringify(data.detail) : res.statusText;
        previewPlaceholder.textContent = msg || "Не удалось показать превью";
        log("Превью: " + (msg || res.status));
        return;
      }
      setPreviewScale(1);
      previewImg.onload = null;
      previewImg.onerror = null;
      previewImg.src = "data:image/png;base64," + data.preview_png_base64;
      previewImg.classList.remove("hidden");
      previewPlaceholder.classList.add("hidden");
    } catch (e) {
      previewPlaceholder.textContent = "Ошибка сети при превью";
      log(String(e));
    } finally {
      if (previewPlaceholder.classList.contains("hidden")) {
        previewPlaceholder.textContent = PLACEHOLDER_DEFAULT;
      }
    }
  }

  previewWrap.addEventListener(
    "wheel",
    (e) => {
      if (previewImg.classList.contains("hidden")) return;
      e.preventDefault();
      setPreviewScale(previewScale * (e.deltaY < 0 ? 1.1 : 0.9));
    },
    { passive: false }
  );

  fileInput.addEventListener("change", async () => {
    const f = fileInput.files?.[0];
    btnAnalyze.disabled = !f;
    if (!f) return;
    statusEl.textContent = `Выбран файл: ${f.name}`;
    clearOutputs();

    const ext = fileExt(f.name);
    const needsServerPreview = ext === "pdf" || ext === "tif" || ext === "tiff";

    if (needsServerPreview) {
      statusEl.textContent = `Выбран файл: ${f.name} — готовим превью…`;
      await loadPreviewFromServer(f);
      statusEl.textContent = `Выбран файл: ${f.name}`;
      return;
    }

    const url = URL.createObjectURL(f);
    previewImg.onerror = () => {
      URL.revokeObjectURL(url);
      previewImg.onerror = null;
      loadPreviewFromServer(f);
    };
    previewImg.onload = () => {
      URL.revokeObjectURL(url);
      previewImg.onerror = null;
      setPreviewScale(1);
    };
    previewImg.src = url;
    previewImg.classList.remove("hidden");
    previewPlaceholder.classList.add("hidden");
  });

  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      const name = tab.dataset.tab;
      document.querySelectorAll(".tab").forEach((t) => t.classList.remove("active"));
      document.querySelectorAll(".tab-panel").forEach((p) => p.classList.remove("active"));
      tab.classList.add("active");
      $("panel-" + name).classList.add("active");
    });
  });

  btnAnalyze.addEventListener("click", async () => {
    const f = fileInput.files?.[0];
    if (!f) return;
    setBusy(true);
    statusEl.textContent = "Анализ...";
    const fd = new FormData();
    fd.append("file", f);
    fd.append("enterprise_settings", JSON.stringify(collectEnterpriseSettings()));
    try {
      const key = ensureBackendApiKey();
      if (!key) {
        statusEl.textContent = "Нужен BACKEND API KEY";
        statusEl.style.color = "var(--error)";
        return;
      }
      const res = await fetch("/api/analyze", { method: "POST", body: fd, headers: buildAuthHeaders() });
      const raw = await res.text();
      let data = {};
      try {
        data = JSON.parse(raw);
      } catch (_) {
        log("Ответ сервера не JSON: " + raw.slice(0, 400));
        statusEl.textContent = "Ошибка сервера (см. ЛОГИ)";
        statusEl.style.color = "var(--error)";
        return;
      }
      if (!data.ok) {
        const reqId = res.headers.get("x-request-id");
        const parts = [data.error_code || data.error || data.detail || `HTTP ${res.status}`];
        if (reqId) parts.push(`request_id=${reqId}`);
        log(`Ошибка: ${parts.join(" | ")}`);
        if (data.error_code === "SECURITY_NOT_CONFIGURED") {
          statusEl.textContent = "Сервер не настроен: задайте BACKEND_ALLOWED_KEYS в .env";
        } else if (data.error_code === "UNAUTHORIZED") {
          statusEl.textContent = "Неверный BACKEND API KEY";
        } else if (data.error_code === "LLM_AUTH_FAILED") {
          statusEl.textContent = "Неверный API_KEY провайдера ИИ (.env)";
        } else if (data.error_code === "LLM_BAD_REQUEST") {
          statusEl.textContent = "Проверьте MODEL_PRIMARY/BASE_URL: запрос отклонен";
        } else if (data.error_code === "LLM_UNAVAILABLE") {
          statusEl.textContent = "Провайдер ИИ временно недоступен";
        } else if (data.error_code === "LLM_TIMEOUT") {
          statusEl.textContent = "Таймаут ответа ИИ";
        } else if (data.error_code === "QUOTA_EXCEEDED") {
          statusEl.textContent = "Дневная квота запросов исчерпана";
        } else if (data.error_code === "RATE_LIMITED" || data.error_code === "RATE_LIMITED_KEY") {
          statusEl.textContent = "Слишком много запросов, попробуйте позже";
        } else {
          statusEl.textContent = "Сбой в работе ИИ";
        }
        statusEl.style.color = "var(--error)";
        return;
      }
      if (!res.ok) {
        const detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail || data);
        log(`HTTP ${res.status}: ${detail}`);
        statusEl.textContent = "Ошибка " + res.status + " — см. ЛОГИ";
        statusEl.style.color = "var(--error)";
        return;
      }
      if (data.ok === false) {
        const err = data.error || "Неизвестная ошибка";
        log("Ошибка: " + err);
        statusEl.textContent = err.length > 140 ? err.slice(0, 137) + "…" : err;
        statusEl.style.color = "var(--error)";
        document.querySelector('.tab[data-tab="logs"]')?.click();
        return;
      }
      lastData = data;
      renderResult(data.validation || [], data.body_lines || []);
      outTech.textContent = data.tech || "";
      outOtk.textContent = data.otk || "";
      outGlossary.textContent = data.glossary || "";
      outEconomics.textContent =
        (data.economics && String(data.economics).trim()) ||
        "Блок ЭКОНОМИЧЕСКИЙ РАСЧЁТ не найден в ответе ИИ. Проверьте полный отчёт во вкладке РЕЗУЛЬТАТ или повторите анализ.";
      if (data.preview_png_base64) {
        setPreviewScale(1);
        previewImg.src = "data:image/png;base64," + data.preview_png_base64;
        previewImg.classList.remove("hidden");
        previewPlaceholder.classList.add("hidden");
      }
      const apiLine = data.api_usage?.summary_ru;
      if (apiLine) {
        log("Расход API: " + apiLine);
      }
      statusEl.textContent = apiLine ? "✅ Анализ завершен — см. ЛОГИ (расход API)" : "✅ Анализ завершен";
      statusEl.style.color = "var(--success)";
    } catch (e) {
      log(String(e));
      statusEl.textContent = "Ошибка сети или сервера";
      statusEl.style.color = "var(--error)";
    } finally {
      setBusy(false);
    }
  });

  async function downloadPost(url, json, filenameFallback) {
    const key = ensureBackendApiKey();
    if (!key) throw new Error("Нужен BACKEND API KEY");
    const res = await fetch(url, {
      method: "POST",
      headers: buildAuthHeaders({ "Content-Type": "application/json" }),
      body: JSON.stringify(json),
    });
    if (!res.ok) {
      let detail = res.statusText;
      try {
        const j = await res.json();
        if (j.detail) detail = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail);
      } catch (_) {}
      throw new Error(detail);
    }
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition");
    let name = filenameFallback;
    if (cd) {
      const m = /filename="?([^";]+)"?/i.exec(cd);
      if (m) name = m[1];
    }
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    a.click();
    URL.revokeObjectURL(a.href);
  }

  btnCopy.addEventListener("click", async () => {
    const text = lastData?.result_plain || outResult.textContent || "";
    if (!text.trim()) {
      log("Нечего копировать");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      log("Текст скопирован в буфер");
    } catch (e) {
      log("Копирование не удалось: " + e);
    }
  });

  btnWord.addEventListener("click", async () => {
    const content = (lastData?.result_plain || "").trim();
    if (!content) {
      log("Сначала выполните анализ");
      return;
    }
    try {
      await downloadPost(
        "/api/export/word",
        {
          title: "ТЕХНИЧЕСКИЙ ОТЧЕТ ПО ЧЕРТЕЖУ",
          content,
          image_base64: lastData?.preview_png_base64
            ? "data:image/png;base64," + lastData.preview_png_base64
            : null,
        },
        "report.docx"
      );
      log("Word сохранён");
    } catch (e) {
      log("Word: " + e.message);
    }
  });

  btnExcel.addEventListener("click", async () => {
    const content = lastData?.result_plain || "";
    if (!content.trim()) {
      log("Сначала выполните анализ");
      return;
    }
    try {
      await downloadPost("/api/export/excel", { content }, "calculation.xlsx");
      log("Excel сохранён");
    } catch (e) {
      log("Excel: " + e.message);
    }
  });

  btnTdTk.addEventListener("click", async () => {
    const content = (outTech.textContent || "").trim();
    if (content.length < 10) {
      log("Нет данных технологии — сначала анализ");
      return;
    }
    try {
      await downloadPost(
        "/api/export/word",
        {
          title: "ТЕХНОЛОГИЧЕСКАЯ КАРТА (ТК)",
          content,
          image_base64: lastData?.preview_png_base64
            ? "data:image/png;base64," + lastData.preview_png_base64
            : null,
        },
        "tech_card.docx"
      );
      log("ТК сохранена");
    } catch (e) {
      log("ТК: " + e.message);
    }
  });

  btnNorm.addEventListener("click", async () => {
    const content = lastData?.result_plain || "";
    if (!content.trim()) {
      log("Сначала выполните анализ");
      return;
    }
    try {
      await downloadPost(
        "/api/export/norms",
        { content, enterprise_settings: lastData?.enterprise_settings || collectEnterpriseSettings() },
        "norming.xlsx"
      );
      log("Нормы сохранены");
    } catch (e) {
      log("Нормы: " + e.message);
    }
  });
})();
