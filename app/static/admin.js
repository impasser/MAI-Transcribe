const ADMIN_BASE = window.location.pathname.replace(/\/+$/, "");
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

function fmtSec(sec) {
  const s = Math.round(Number(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m} 分 ${r} 秒`;
}

async function loadAdminSession() {
  const res = await fetch(`${ADMIN_BASE}/api/me`);
  if (!res.ok) {
    el("admin-login-view").classList.remove("hidden");
    el("admin-app-view").classList.add("hidden");
    return false;
  }
  const data = await res.json();
  el("admin-login-view").classList.add("hidden");
  el("admin-app-view").classList.remove("hidden");
  el("admin-info").textContent = `管理員：${data.username} ｜ 模型：${data.model} ｜ 紀錄保留：${data.retention_days} 天`;
  el("retention-desc").textContent = `系統會於啟動時與每 24 小時自動清理超過 ${data.retention_days} 天（約 3 個月）的使用紀錄與登入紀錄。`;
  el("new-quota").value = data.default_monthly_quota_minutes || 60;
  await Promise.all([loadUsers(), loadUsageLogs(), loadLoginLogs()]);
  return true;
}

async function loadUsers() {
  const res = await fetch(`${ADMIN_BASE}/api/users`);
  if (!res.ok) return;
  const data = await res.json();
  const tbody = el("users-body");
  if (!data.users.length) {
    tbody.innerHTML = '<tr><td colspan="7" class="muted">尚無使用者</td></tr>';
    return;
  }
  tbody.innerHTML = data.users
    .map((u) => {
      const quotaMin = Math.round(u.monthly_quota_seconds / 60);
      const qType = u.quota_type === "total" ? "total" : "monthly";
      const quotaTypeBadge =
        qType === "total"
          ? '<span class="badge badge-run">總計可用</span>'
          : '<span class="badge badge-wait">每月免費</span>';
      const statusBadge = u.is_active
        ? '<span class="badge badge-ok">啟用</span>'
        : '<span class="badge badge-err">停用</span>';
      return `<tr>
        <td>${u.id}</td>
        <td><strong>${escapeHtml(u.username)}</strong></td>
        <td>${escapeHtml(u.display_name)}</td>
        <td>${statusBadge}</td>
        <td>${quotaTypeBadge}</td>
        <td>${fmtSec(u.used_seconds)} / ${quotaMin} 分鐘</td>
        <td>
          <div style="display:flex; gap:6px; flex-wrap:wrap;">
            <button class="btn btn-secondary btn-sm" onclick="editQuota(${u.id}, ${quotaMin}, '${qType}')">改配額</button>
            <button class="btn btn-secondary btn-sm" onclick="resetPassword(${u.id})">改密碼</button>
            <button class="btn btn-secondary btn-sm" onclick="toggleActive(${u.id}, ${u.is_active ? "false" : "true"})">${u.is_active ? "停用" : "啟用"}</button>
            <button class="btn btn-danger btn-sm" onclick="deleteUser(${u.id}, '${escapeHtml(u.username)}')">刪除</button>
          </div>
        </td>
      </tr>`;
    })
    .join("");
}

window.editQuota = (id, currentMin, currentType) => {
  el("edit-quota-user-id").value = String(id);
  el("edit-quota-type").value = currentType === "total" ? "total" : "monthly";
  el("edit-quota-minutes").value = String(currentMin);
  el("edit-quota-modal").classList.remove("hidden");
};

el("edit-quota-cancel").addEventListener("click", () => {
  el("edit-quota-modal").classList.add("hidden");
});

el("edit-quota-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const id = Number(el("edit-quota-user-id").value);
  const minutes = Number(el("edit-quota-minutes").value);
  const quotaType = el("edit-quota-type").value;
  if (Number.isNaN(minutes) || minutes < 0) return alert("請輸入有效的非負整數");
  const res = await fetch(`${ADMIN_BASE}/api/users/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      monthly_quota_minutes: Math.round(minutes),
      quota_type: quotaType,
    }),
  });
  if (res.ok) {
    el("edit-quota-modal").classList.add("hidden");
    await loadUsers();
  } else {
    alert("更新失敗");
  }
});

window.resetPassword = async (id) => {
  const pw = prompt("請輸入新密碼（至少 4 碼）：");
  if (!pw) return;
  if (pw.length < 4) return alert("密碼至少需要 4 碼");
  const res = await fetch(`${ADMIN_BASE}/api/users/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: pw }),
  });
  if (res.ok) alert("密碼已更新");
  else alert("更新失敗");
};

window.toggleActive = async (id, nextActive) => {
  const res = await fetch(`${ADMIN_BASE}/api/users/${id}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ is_active: nextActive }),
  });
  if (res.ok) await loadUsers();
};

window.deleteUser = async (id, username) => {
  if (!confirm(`確定要刪除使用者「${username}」嗎？`)) return;
  const res = await fetch(`${ADMIN_BASE}/api/users/${id}`, { method: "DELETE" });
  if (res.ok) await loadUsers();
};

async function loadUsageLogs() {
  const q = el("filter-usage-user").value.trim();
  const url = `${ADMIN_BASE}/api/usage-logs?limit=200${q ? `&username=${encodeURIComponent(q)}` : ""}`;
  const res = await fetch(url);
  if (!res.ok) return;
  const data = await res.json();
  const tbody = el("usage-body");
  if (!data.logs.length) {
    tbody.innerHTML = '<tr><td colspan="8" class="muted">尚無使用紀錄</td></tr>';
    return;
  }
  tbody.innerHTML = data.logs
    .map((r) => {
      const badge =
        r.status === "success"
          ? '<span class="badge badge-ok">成功</span>'
          : `<span class="badge badge-err" title="${escapeHtml(r.error_message)}">失敗</span>`;
      return `<tr>
        <td>${escapeHtml(fmtUtc8(r.created_at))}</td>
        <td><strong>${escapeHtml(r.username)}</strong></td>
        <td class="wrap">${escapeHtml(r.filename)}</td>
        <td>${r.file_type === "video" ? "影片" : "音訊"}</td>
        <td>${fmtSec(r.audio_duration_seconds)}</td>
        <td>${(r.processing_ms / 1000).toFixed(2)} 秒 (${r.processing_ms} ms)</td>
        <td>${escapeHtml(r.model)}</td>
        <td>${badge}</td>
      </tr>`;
    })
    .join("");
}

async function loadLoginLogs() {
  const q = el("filter-login-user").value.trim();
  const url = `${ADMIN_BASE}/api/login-logs?limit=200${q ? `&username=${encodeURIComponent(q)}` : ""}`;
  const res = await fetch(url);
  if (!res.ok) return;
  const data = await res.json();
  const tbody = el("login-body");
  if (!data.logs.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="muted">尚無登入紀錄</td></tr>';
    return;
  }
  tbody.innerHTML = data.logs
    .map((r) => {
      const badge = r.success
        ? '<span class="badge badge-ok">成功</span>'
        : '<span class="badge badge-err">失敗</span>';
      return `<tr>
        <td>${escapeHtml(fmtUtc8(r.created_at))}</td>
        <td><strong>${escapeHtml(r.username)}</strong></td>
        <td>${escapeHtml(r.ip_address)}</td>
        <td>${badge}</td>
        <td>${escapeHtml(r.reason)}</td>
        <td class="wrap muted">${escapeHtml(r.user_agent)}</td>
      </tr>`;
    })
    .join("");
}

el("admin-login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  el("admin-login-error").classList.add("hidden");
  const res = await fetch(`${ADMIN_BASE}/api/login`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: el("adm-username").value,
      password: el("adm-password").value,
    }),
  });
  const data = await res.json();
  if (!res.ok) {
    el("admin-login-error").textContent = data.detail || "登入失敗";
    el("admin-login-error").classList.remove("hidden");
  } else {
    el("adm-password").value = "";
    await initTheme();
loadAdminSession();
  }
});

el("admin-logout-btn").addEventListener("click", async () => {
  await fetch(`${ADMIN_BASE}/api/logout`, { method: "POST" });
  await initTheme();
loadAdminSession();
});

el("new-quota-type").addEventListener("change", (e) => {
  el("new-quota-label").textContent =
    e.target.value === "total" ? "總計可用配額（分鐘）" : "每月免費配額（分鐘）";
});

el("create-user-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const msg = el("user-msg");
  msg.classList.add("hidden");
  const res = await fetch(`${ADMIN_BASE}/api/users`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      username: el("new-username").value.trim(),
      display_name: el("new-display").value.trim(),
      password: el("new-password").value,
      monthly_quota_minutes: Number(el("new-quota").value),
      quota_type: el("new-quota-type").value,
      is_active: true,
    }),
  });
  const data = await res.json();
  msg.classList.remove("hidden", "alert-ok", "alert-err");
  if (!res.ok) {
    msg.classList.add("alert-err");
    msg.textContent = data.detail || "建立失敗";
  } else {
    msg.classList.add("alert-ok");
    msg.textContent = `已建立使用者 ${data.user.username}`;
    el("create-user-form").reset();
    el("new-quota-label").textContent = "每月免費配額（分鐘）";
    await loadUsers();
  }
});

document.querySelectorAll(".tab-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".tab-panel").forEach((p) => p.classList.add("hidden"));
    btn.classList.add("active");
    el(`tab-${btn.dataset.tab}`).classList.remove("hidden");
  });
});

el("refresh-users-btn").addEventListener("click", loadUsers);
el("refresh-usage-btn").addEventListener("click", loadUsageLogs);
el("refresh-login-btn").addEventListener("click", loadLoginLogs);
el("cleanup-btn").addEventListener("click", async () => {
  const res = await fetch(`${ADMIN_BASE}/api/cleanup`, { method: "POST" });
  if (res.ok) {
    const data = await res.json();
    el("cleanup-msg").textContent = `清理完成：已刪除 ${data.usage_deleted} 筆使用紀錄、${data.login_deleted} 筆登入紀錄（基準時間 ${data.cutoff} 之前）。`;
    el("cleanup-msg").classList.remove("hidden");
    await Promise.all([loadUsageLogs(), loadLoginLogs()]);
  }
});

initTheme();
loadAdminSession();
