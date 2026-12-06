# Azure AI MAI-Transcribe-2.5 語音轉文字平台

多帳號語音／影片轉文字系統，整合 Azure Speech `MAI-Transcribe-2.5` 模型與後端 `FFmpeg` 自動音軌提取。

## 功能特色

- **隱藏式自訂管理後台**：預設 `/admin`，可透過環境變數 `ADMIN_PATH` 自訂（例如 `ADMIN_PATH=my-secret-portal` 則網址為 `/my-secret-portal`）。使用者登入頁與登入後介面**完全不顯示任何管理員連結**。
- **帳號與每月免費配額**：管理員可新增／停用／刪除帳號、重設密碼、設定每位使用者每月免費額度（分鐘），跨月自動依 `YYYY-MM` 重算。
- **完整稽核紀錄（保留 6 個月）**：後台可查詢使用者使用紀錄（含檔案類型、音訊長度、實際處理耗時 `ms`、狀態）與登入紀錄（登入時間、IP、User-Agent、成功／失敗），啟動時與每 24 小時自動清理超過 `RETENTION_DAYS`（預設 180 天）的舊紀錄。
- **影片自動提取音訊 + 多檔逐個處理**：支援手機與桌面瀏覽器，可一次選擇多個影片或音訊檔案，依序逐個上傳、由容器內 FFmpeg 提取音軌並送往 `MAI-Transcribe-2.5`。
- **10 種格式匯出**：`TXT`、`SRT`、`VTT`、`LRC`、`ASS`、`CSV`（含 UTF-8 BOM）、`Markdown (.md)`、`JSON`、`HTML`、`DOCX`。
- **多架構容器**：透過 GitHub Actions 自動建置 `linux/amd64`（x86）與 `linux/arm64`（ARM）映像檔至 `ghcr.io`。

## 快速啟動

1. 複製 `.env.example` 為 `.env` 並填入你的 Azure 與管理員設定：
   ```bash
   cp .env.example .env
   ```
2. 使用 Docker Compose 啟動：
   ```bash
   docker compose up -d --build
   ```
3. 使用者登入：`http://localhost:8000/`
4. 管理後台：`http://localhost:8000/${ADMIN_PATH}`（預設 `/admin`，若設為 `my-secret-portal` 則為 `/my-secret-portal`）
