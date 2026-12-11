const EXPORT_FORMATS = [
  { id: "txt", label: "TXT" },
  { id: "srt", label: "SRT" },
  { id: "vtt", label: "VTT" },
  { id: "lrc", label: "LRC" },
  { id: "ass", label: "ASS" },
  { id: "csv", label: "CSV" },
  { id: "md", label: "Markdown" },
  { id: "json", label: "JSON" },
  { id: "html", label: "HTML" },
  { id: "docx", label: "DOCX" },
];

let queueItems = [];
let isProcessing = false;

const THEME_STORAGE_KEY = "mai_theme";
const el = (id) => document.getElementById(id);

function applyTheme(theme) {
  const isDark = theme === "dark";
  if (isDark) {
    document.documentElement.setAttribute("data-theme", "dark");
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  const btn = el("theme-toggle-btn");
  if (btn) {
    btn.textContent = isDark ? "☀️ 亮色風格" : "🌙 深色風格";
  }
}

function initTheme() {
  let saved = "light";
  try {
    saved = localStorage.getItem(THEME_STORAGE_KEY) || "light";
  } catch {
    saved = "light";
  }
  applyTheme(saved);
  const btn = el("theme-toggle-btn");
  if (btn) {
    btn.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme") === "dark" ? "dark" : "light";
      const next = current === "dark" ? "light" : "dark";
      try {
        localStorage.setItem(THEME_STORAGE_KEY, next);
      } catch {
        // ignore
      }
      applyTheme(next);
    });
  }
}

function fmtSec(sec) {
  const s = Math.round(Number(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return m > 0 ? `${m} 分 ${r} 秒` : `${r} 秒`;
}

function fmtClock(ms) {
  const totalSec = Math.floor((ms || 0) / 1000);
  const h = Math.floor(totalSec / 3600);
  const m = Math.floor((totalSec % 3600) / 60);
  const s = totalSec % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
}

function getSelectedFormats() {
  return Array.from(document.querySelectorAll(".fmt-check:checked")).map((c) => c.value);
}

function initFormatPicker() {
  const picker = el("export-format-picker");
  const defaults = new Set(["txt", "srt", "docx"]);
  picker.innerHTML = EXPORT_FORMATS.map(
    (f) => `<label class="checkbox-row" style="margin:0; font-size:0.88rem;">
      <input type="checkbox" class="fmt-check" value="${f.id}" ${defaults.has(f.id) ? "checked" : ""}>
      <span>${f.label}</span>
    </label>`
  ).join("");
  el("fmt-select-all").addEventListener("click", () => {
    document.querySelectorAll(".fmt-check").forEach((c) => (c.checked = true));
  });
  el("fmt-clear-all").addEventListener("click", () => {
    document.querySelectorAll(".fmt-check").forEach((c) => (c.checked = false));
  });
}

function includeSpeakerInExport() {
  const box = el("opt-export-speaker");
  return box ? box.checked : true;
}

window.downloadSelectedZip = (logId) => {
  const fmts = getSelectedFormats();
  if (!fmts.length) {
    alert("請先在上方勾選至少一種匯出格式");
    return;
  }
  const inc = includeSpeakerInExport() ? "true" : "false";
  window.location.href = `/api/export-zip/${logId}?formats=${encodeURIComponent(fmts.join(","))}&include_speaker=${inc}`;
};

function renderExportControls(logId) {
  const inc = includeSpeakerInExport() ? "true" : "false";
  const singleBtns = EXPORT_FORMATS.map(
    (f) => `<a class="btn btn-secondary btn-sm" href="/api/export/${logId}/${f.id}?include_speaker=${inc}">${f.label}</a>`
  ).join("");
  return `<button class="btn btn-sm" type="button" onclick="downloadSelectedZip(${logId})">打包下載已選 (ZIP)</button>${singleBtns}`;
}

function fmtUtc8(isoStr) {
  if (!isoStr) return "";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return isoStr;
  return new Intl.DateTimeFormat("sv-SE", {
    timeZone: "Asia/Taipei",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(d);
}

function escapeHtml(str) {
  return String(str || "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function updateQuotaUI(quota) {
  const used = Number(quota.used_seconds || 0);
  const total = Number(quota.quota_seconds || 0);
  const remain = Number(quota.remaining_seconds || 0);
  const isTotal = quota.quota_type === "total";
  const pct = total > 0 ? Math.min(100, Math.round((used / total) * 100)) : 100;
  el("quota-title").textContent = isTotal ? "當前剩餘配額" : "本月當前剩餘配額";
  const prefix = isTotal ? "總配額" : `${quota.year_month}`;
  el("quota-text").textContent = `${prefix}｜剩餘 ${fmtSec(remain)}（已用 ${fmtSec(used)} / 上限 ${fmtSec(total)}）`;
  el("quota-bar").style.width = `${pct}%`;
}

async function loadSiteInfo() {
  try {
    const res = await fetch("/api/site-info");
    if (!res.ok) return;
    const info = await res.json();
    if (info.remember_days) {
      el("login-remember-label").textContent = `保留 ${info.remember_days} 天登入（自動登入）`;
    }
    if (info.footer_text) {
      el("site-footer").textContent = info.footer_text;
      el("site-footer").classList.remove("hidden");
    }
  } catch {
    // ignore
  }
}

async function loadSession() {
  const res = await fetch("/api/me");
  if (!res.ok) {
    el("login-view").classList.remove("hidden");
    el("app-view").classList.add("hidden");
    return false;
  }
  const data = await res.json();
  el("login-view").classList.add("hidden");
  el("app-view").classList.remove("hidden");
  el("user-greeting").textContent = `歡迎，${data.display_name || data.username}`;
  updateQuotaUI(data.quota);
  await loadHistory();
  return true;
}

async function loadHistory() {
  const res = await fetch("/api/history");
  if (!res.ok) return;
  const data = await res.json();
  const tbody = el("history-body");
  if (!data.items.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="muted">尚無轉錄紀錄</td></tr>';
    return;
  }
  tbody.innerHTML = data.items
    .map((item) => {
      const statusBadge =
        item.status === "success"
          ? '<span class="badge badge-ok">成功</span>'
          : `<span class="badge badge-err" title="${escapeHtml(item.error_message)}">失敗</span>`;
      const exportCell =
        item.status === "success"
          ? `<div class="export-bar" style="margin-top:0;">${renderExportControls(item.id)}</div>`
          : `<span class="muted">${escapeHtml(item.error_message || "-")}</span>`;
      return `<tr>
        <td>${escapeHtml(fmtUtc8(item.created_at))}</td>
        <td class="wrap">${escapeHtml(item.filename)}</td>
        <td>${item.file_type === "video" ? "影片" : "音訊"}</td>
        <td>${fmtSec(item.audio_duration_seconds)}</td>
        <td>${(item.processing_ms / 1000).toFixed(2)} 秒</td>
        <td>${statusBadge}</td>
        <td class="wrap">${exportCell}</td>
      </tr>`;
    })
    .join("");
}

function addFiles(files) {
  let skipped = 0;
  for (const file of files) {
    const exists = queueItems.some(
      (q) =>
        q.status !== "error" &&
        q.file.name === file.name &&
        q.file.size === file.size &&
        q.file.lastModified === file.lastModified
    );
    if (exists) {
      skipped += 1;
      continue;
    }
    queueItems.push({
      id: `${Date.now()}-${Math.random().toString(16).slice(2)}`,
      file,
      status: "waiting",
      message: "排隊中",
      result: null,
    });
  }
  if (skipped > 0) {
    alert(`已自動略過 ${skipped} 個重複的檔案。`);
  }
  renderQueue();
}

window.removeQueueItem = (itemId) => {
  queueItems = queueItems.filter((q) => !(q.id === itemId && q.status !== "running"));
  renderQueue();
};

function getItemBadgeClass(status) {
  if (status === "running") return "badge-run";
  if (status === "success") return "badge-ok";
  if (status === "error") return "badge-err";
  return "badge-wait";
}

function renderSelectedFiles() {
  const box = el("selected-files-box");
  const list = el("selected-files-list");
  const countEl = el("selected-files-count");
  if (!box || !list || !countEl) return;
  if (!queueItems.length) {
    box.classList.add("hidden");
    list.innerHTML = "";
    return;
  }
  const waitingCount = queueItems.filter((q) => q.status === "waiting").length;
  countEl.textContent = `已選擇 ${queueItems.length} 個檔案（待處理 ${waitingCount} 個）`;
  box.classList.remove("hidden");
  list.innerHTML = queueItems
    .map((item) => {
      const badgeClass = getItemBadgeClass(item.status);
      const sizeMb = (item.file.size / (1024 * 1024)).toFixed(2);
      const removeBtn =
        item.status !== "running"
          ? `<button class="btn btn-secondary btn-sm" type="button" onclick="removeQueueItem('${item.id}')">移除</button>`
          : "";
      return `<div class="selected-file-row">
        <span class="selected-file-name" title="${escapeHtml(item.file.name)}"><strong>${escapeHtml(item.file.name)}</strong></span>
        <div class="selected-file-meta">
          <span class="muted">${sizeMb} MB</span>
          <span class="badge ${badgeClass}">${escapeHtml(item.message)}</span>
          ${removeBtn}
        </div>
      </div>`;
    })
    .join("");
}

function renderQueue() {
  renderSelectedFiles();
  const section = el("queue-section");
  const list = el("queue-list");
  if (!queueItems.length) {
    section.classList.add("hidden");
    el("start-btn").disabled = true;
    return;
  }
  section.classList.remove("hidden");
  el("start-btn").disabled = isProcessing || !queueItems.some((q) => q.status === "waiting");

  list.innerHTML = queueItems
    .map((item) => {
      const badgeClass = getItemBadgeClass(item.status);

      let detailHtml = "";
      if (item.result) {
        const exportsHtml = renderExportControls(item.result.log_id);
        const segsHtml = item.result.segments
          .map(
            (s) => `<div class="seg-line">
              <span class="seg-time">[${fmtClock(s.start_ms)} - ${fmtClock(s.end_ms)}]</span>
              ${s.speaker ? `<span class="seg-speaker">${escapeHtml(s.speaker)}</span>` : ""}
              <span>${escapeHtml(s.text)}</span>
            </div>`
          )
          .join("");
        detailHtml = `
          <div class="muted" style="margin-top:6px;">
            長度：${fmtSec(item.result.audio_duration_seconds)} ｜ 處理耗時：${(item.result.processing_ms / 1000).toFixed(2)} 秒
          </div>
          <div class="export-bar">${exportsHtml}</div>
          <div class="transcript-box">${segsHtml || '<span class="muted">（無文字內容）</span>'}</div>
        `;
      }

      const removeBtn =
        item.status !== "running"
          ? `<button class="btn btn-secondary btn-sm" type="button" onclick="removeQueueItem('${item.id}')">移除</button>`
          : "";

      return `<div class="queue-item">
        <div class="queue-head">
          <strong>${escapeHtml(item.file.name)}</strong>
          <div style="display:flex; align-items:center; gap:6px;">
            <span class="badge ${badgeClass}">${escapeHtml(item.message)}</span>
            ${removeBtn}
          </div>
        </div>
        <div class="muted">${(item.file.size / (1024 * 1024)).toFixed(2)} MB</div>
        ${detailHtml}
      </div>`;
    })
    .join("");
}

async function processQueueSequentially() {
  if (isProcessing) return;
  isProcessing = true;
  el("start-btn").disabled = true;

  for (const item of queueItems) {
    if (item.status !== "waiting") continue;
    item.status = "running";
    item.message = "上傳與語音處理中...";
    renderQueue();

    const fd = new FormData();
    fd.append("file", item.file);
    fd.append("diarization", el("opt-diarization").checked ? "true" : "false");
    const scriptEl = document.querySelector('input[name="chinese-script"]:checked');
    fd.append("chinese_script", scriptEl ? scriptEl.value : "traditional");
    fd.append("locales", el("opt-locales").value.trim());
    fd.append("phrases", el("opt-phrases").value.trim());

    try {
      const res = await fetch("/api/transcribe", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) {
        item.status = "error";
        item.message = data.detail || "處理失敗";
      } else {
        item.status = "success";
        item.message = "完成";
        item.result = data;
        if (data.quota) updateQuotaUI(data.quota);
      }
    } catch (err) {
      item.status = "error";
      item.message = `網路或連線錯誤：${err.message}`;
    }
    renderQueue();
  }

  isProcessing = false;
  renderQueue();
  await loadHistory();
}

el("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  el("login-error").classList.add("hidden");
  el("login-btn").disabled = true;
  try {
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: el("login-username").value,
        password: el("login-password").value,
        remember_me: el("login-remember").checked,
      }),
    });
    const data = await res.json();
    if (!res.ok) {
      el("login-error").textContent = data.detail || "登入失敗";
      el("login-error").classList.remove("hidden");
    } else {
      el("login-password").value = "";
      await function syncSpeakerOptions() {
  const diar = el("opt-diarization");
  const exp = el("opt-export-speaker");
  const row = el("opt-export-speaker-row");
  if (!diar.checked) {
    exp.checked = false;
    exp.disabled = true;
    row.classList.add("disabled");
  } else {
    exp.disabled = false;
    row.classList.remove("disabled");
  }
}

el("opt-diarization").addEventListener("change", () => {
  syncSpeakerOptions();
  renderQueue();
  loadHistory();
});

el("opt-export-speaker").addEventListener("change", () => {
  renderQueue();
  loadHistory();
});

el("clear-history-btn").addEventListener("click", async () => {
  if (!confirm("確定要清理您的近期轉錄紀錄與暫存文字嗎？（當月已用配額不受影響）")) return;
  const res = await fetch("/api/history", { method: "DELETE" });
  if (res.ok) await loadHistory();
});

initTheme();
syncSpeakerOptions();
initFormatPicker();
loadSiteInfo();
loadSession();
    }
  } finally {
    el("login-btn").disabled = false;
  }
});

el("logout-btn").addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  queueItems = [];
  await function syncSpeakerOptions() {
  const diar = el("opt-diarization");
  const exp = el("opt-export-speaker");
  const row = el("opt-export-speaker-row");
  if (!diar.checked) {
    exp.checked = false;
    exp.disabled = true;
    row.classList.add("disabled");
  } else {
    exp.disabled = false;
    row.classList.remove("disabled");
  }
}

el("opt-diarization").addEventListener("change", () => {
  syncSpeakerOptions();
  renderQueue();
  loadHistory();
});

el("opt-export-speaker").addEventListener("change", () => {
  renderQueue();
  loadHistory();
});

el("clear-history-btn").addEventListener("click", async () => {
  if (!confirm("確定要清理您的近期轉錄紀錄與暫存文字嗎？（當月已用配額不受影響）")) return;
  const res = await fetch("/api/history", { method: "DELETE" });
  if (res.ok) await loadHistory();
});

initTheme();
syncSpeakerOptions();
initFormatPicker();
loadSiteInfo();
loadSession();
});

const dropzone = el("dropzone");
const fileInput = el("file-input");

dropzone.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", (e) => {
  if (e.target.files.length) addFiles(e.target.files);
  fileInput.value = "";
});
dropzone.addEventListener("dragover", (e) => {
  e.preventDefault();
  dropzone.classList.add("dragover");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
dropzone.addEventListener("drop", (e) => {
  e.preventDefault();
  dropzone.classList.remove("dragover");
  if (e.dataTransfer.files.length) addFiles(e.dataTransfer.files);
});

el("start-btn").addEventListener("click", processQueueSequentially);
el("clear-btn").addEventListener("click", () => {
  if (isProcessing) return;
  queueItems = [];
  renderQueue();
});
el("refresh-history-btn").addEventListener("click", loadHistory);

function syncSpeakerOptions() {
  const diar = el("opt-diarization");
  const exp = el("opt-export-speaker");
  const row = el("opt-export-speaker-row");
  if (!diar.checked) {
    exp.checked = false;
    exp.disabled = true;
    row.classList.add("disabled");
  } else {
    exp.disabled = false;
    row.classList.remove("disabled");
  }
}

el("opt-diarization").addEventListener("change", () => {
  syncSpeakerOptions();
  renderQueue();
  loadHistory();
});

el("opt-export-speaker").addEventListener("change", () => {
  renderQueue();
  loadHistory();
});

el("clear-history-btn").addEventListener("click", async () => {
  if (!confirm("確定要清理您的近期轉錄紀錄與暫存文字嗎？（當月已用配額不受影響）")) return;
  const res = await fetch("/api/history", { method: "DELETE" });
  if (res.ok) await loadHistory();
});

initTheme();
syncSpeakerOptions();
initFormatPicker();
loadSiteInfo();
loadSession();
