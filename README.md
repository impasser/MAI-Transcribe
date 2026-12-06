# Azure AI MAI-Transcribe-2.5 語音轉文字平台

多帳號語音／影片轉文字系統，整合 Azure Speech `MAI-Transcribe-2.5` 模型與後端 `FFmpeg` 自動音軌提取。

## 功能特色

- **隱藏式自訂管理後台**：預設 `/admin`，可透過環境變數 `ADMIN_PATH` 自訂（例如 `ADMIN_PATH=my-secret-portal` 則網址為 `/my-secret-portal`）。使用者登入頁與登入後介面**完全不顯示任何管理員連結**。
- **帳號與每月免費配額**：管理員可新增／停用／刪除帳號、重設密碼、設定每位使用者每月免費額度（分鐘），跨月自動依 `YYYY-MM` 重算。
- **完整稽核紀錄（保留 6 個月）**：後台可查詢使用者使用紀錄（含檔案類型、音訊長度、實際處理耗時 `ms`、狀態）與登入紀錄（登入時間、IP、User-Agent、成功／失敗），啟動時與每 24 小時自動清理超過 `RETENTION_DAYS`（預設 180 天）的舊紀錄。
- **影片自動提取音訊 + 多檔逐個處理**：支援手機與桌面瀏覽器，可一次選擇多個影片或音訊檔案，依序逐個上傳、由容器內 FFmpeg 提取音軌並送往 `MAI-Transcribe-2.5`。
- **10 種格式匯出與多選打包**：支援 `TXT`、`SRT`、`VTT`、`LRC`、`ASS`、`CSV`（含 UTF-8 BOM）、`Markdown (.md)`、`JSON`、`HTML`、`DOCX`，並支援勾選多種格式一鍵打包為 `.zip` 下載。
- **多架構容器**：透過 GitHub Actions 自動建置 `linux/amd64`（x86）與 `linux/arm64`（ARM）映像檔至 `ghcr.io`。

---

## 環境變數參數說明

所有設定皆透過環境變數傳入（可寫在 `.env` 檔或容器平台設定中）：

| 變數名稱 | 必填 | 預設值 | 說明 |
| :--- | :---: | :--- | :--- |
| `AZURE_SPEECH_ENDPOINT` | **是** | 無 | Azure Speech / AI Foundry 資源端點，例如 `https://your-resource.cognitiveservices.azure.com` |
| `AZURE_SPEECH_KEY` | **是** | 無 | Azure Speech 資源的金鑰（Key 1 或 Key 2） |
| `AZURE_SPEECH_API_VERSION` | 否 | `2025-10-15` | Azure Fast Transcription API 版本 |
| `MAI_MODEL` | 否 | `MAI-Transcribe-2.5` | 使用的轉錄模型名稱（可選 `MAI-Transcribe-2.5` 或 `MAI-Transcribe-2`） |
| `ADMIN_PATH` | 否 | `admin` | 管理後台路徑名稱（勿加斜線 `/`），例如設為 `my-secret-portal` 則後台位於 `/my-secret-portal` |
| `ADMIN_USERNAME` | **建議設定** | `admin` | 管理後台登入帳號 |
| `ADMIN_PASSWORD` | **建議設定** | `admin123456` | 管理後台登入密碼（正式環境務必改為強密碼） |
| `SECRET_KEY` | **建議設定** | 開發用預設字串 | 用於簽署登入 Session Cookie 的密鑰，建議使用 32 字元以上隨機字串 |
| `DEFAULT_MONTHLY_QUOTA_MINUTES` | 否 | `60` | 後台新增使用者時的預設每月免費配額（分鐘） |
| `RETENTION_DAYS` | 否 | `180` | 使用紀錄與登入紀錄保留天數（預設 180 天 = 6 個月） |
| `MAX_UPLOAD_MB` | 否 | `500` | 單一檔案上傳大小上限（MB） |
| `SESSION_TTL_HOURS` | 否 | `168` | 登入狀態有效時間（小時，預設 168 小時 = 7 天） |
| `DB_PATH` | 否 | `/app/data/app.db` | SQLite 資料庫檔案路徑（建議掛載在持久化 Volume 內） |
| `TEMP_DIR` | 否 | `/tmp/mai_transcribe` | 上傳影片與 FFmpeg 轉檔暫存目錄（轉錄完成後會自動清除） |
| `PORT` | 否 | `8000` | 容器內服務監聽埠號 |

> 產生隨機 `SECRET_KEY` 的指令範例：
> ```bash
> openssl rand -hex 32
> ```

---

## 部署方式

### 方式 A：直接使用 GitHub 編譯好的容器映像檔（推薦）

本專案透過 GitHub Actions 自動建置並推送 `linux/amd64` 與 `linux/arm64` 多架構映像檔至 `ghcr.io/impasser/mai-transcribe:latest`。

1. 建立工作目錄與 `.env` 設定檔：
   ```bash
   mkdir mai-transcribe && cd mai-transcribe
   ```
   建立 `.env` 檔案並填入你的實際參數：
   ```env
   AZURE_SPEECH_ENDPOINT=https://your-resource.cognitiveservices.azure.com
   AZURE_SPEECH_KEY=your-azure-speech-key
   ADMIN_PATH=my-secret-portal
   ADMIN_USERNAME=admin
   ADMIN_PASSWORD=your-strong-password
   SECRET_KEY=your-random-64-char-hex-secret
   DEFAULT_MONTHLY_QUOTA_MINUTES=60
   RETENTION_DAYS=180
   MAX_UPLOAD_MB=500
   ```
2. 啟動容器（將本機 `./data` 掛載到 `/app/data` 保存資料庫與紀錄）：
   ```bash
   docker run -d \
     --name mai-transcribe \
     --restart unless-stopped \
     -p 8000:8000 \
     --env-file .env \
     -v $(pwd)/data:/app/data \
     ghcr.io/impasser/mai-transcribe:latest
   ```

### 方式 B：從原始碼建置啟動（Docker Compose）

1. 複製 `.env.example` 為 `.env` 並填入實際參數：
   ```bash
   cp .env.example .env
   ```
2. 啟動服務：
   ```bash
   docker compose up -d --build
   ```

---

## 訪問位址

- **一般使用者登入與工作台**：`http://localhost:8000/`
- **管理後台**：`http://localhost:8000/${ADMIN_PATH}`（預設 `/admin`，若環境變數 `ADMIN_PATH=my-secret-portal` 則為 `/my-secret-portal`）
