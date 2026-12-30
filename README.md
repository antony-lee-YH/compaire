# Compaire

Compaire 是一組用於比較向量資料儲存與版本差異的 Python 工具。它支援 Redis、Azure Blob Storage、Pickle 檔案，以及 Pickle 與上述儲存來源之間的效能與資料差異分析。

## 功能

- 比對 V50、V51、V60 的 Pickle DataFrame 與 Redis 內容
- 比對兩個 Pickle 檔案的遞迴內容與浮點容許誤差
- 比較 Redis 與 Pickle 的讀寫效能
- 比較 Azure Blob Storage 與 Pickle 的讀寫效能
- 比較 Redis 與 Azure Blob Storage 的讀寫效能
- 驗證 Pickle 路徑、Redis 連線及 Azure Blob Storage 連線
- 將差異輸出成 JSON

## 安裝需求

- Windows 10 / 11
- Python 3.12 建議
- Redis 或 Azure Redis Enterprise（效能或資料比對）
- Azure Blob Storage 帳戶或 Azurite（Blob 效能比對）
- 可讀取的 UNC Pickle 路徑或本機 Pickle 檔案

主要 Python 套件：

- `redis`
- `azure-storage-blob`
- `python-dotenv`
- `numpy`
- `pandas`

## 安裝

在專案根目錄執行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

如果 PowerShell 阻擋虛擬環境啟用腳本，可以改用：

```powershell
.\.venv\Scripts\activate.bat
```

## 環境設定

不要把 Redis 密碼、Azure 儲存體連線字串或其他密鑰提交到版控。

專案提供的環境檔用途如下：

| 檔案 | 用途 |
|---|---|
| `env/.env.example` | 設定範本 |
| `env/.env.local` | Pickle、Redis 與 Azure 共用設定 |

所有相關腳本均讀取 `env/.env.local`；已設定的環境變數優先於檔案中的值。效能測試的 `--host` 與 `--port` 參數可覆蓋 Redis 主機及連接埠。

先複製範本：

```powershell
Copy-Item env\.env.example env\.env.local
```

然後填入實際設定：

```dotenv
# Pickle 檔案
VECTOR_PKL_V50=D:\vectors\aia_v50.pickle
VECTOR_PKL_V51=D:\vectors\aia_v51.pickle
VECTOR_PKL_V60=D:\vectors\aia_v60.pickle
VECTOR_PKL_GENIO=

# Redis
REDIS_HOST=your-redis-host
REDIS_PORT=10000
REDIS_USERNAME=
REDIS_PASSWORD=
REDIS_SSL=true

# Azure Blob Storage
AZURE_STORAGE_CONNECTION_STRING=
```

如需在本機使用 Azurite，可設定：

```dotenv
AZURE_STORAGE_CONNECTION_STRING=UseDevelopmentStorage=true
```

## 連線與檔案檢查

檢查 Redis：

```powershell
python test\integration\test_redis_connection.py
```

檢查 Azure Blob Storage：

```powershell
python test\integration\test_azure_blob_connection.py
```

檢查環境變數或 `env/.env.local` 中的 Pickle 路徑（四個 `VECTOR_PKL_*` 設定皆須填入）：

```powershell
python test\integration\test_pickle_exists.py
```

檢查指定 Pickle：

```powershell
python test\integration\test_pickle_exists.py "D:\vectors\example.pickle"
```

## 向量資料比對

比對 V50：

```powershell
python src\compare_v50_redis.py
```

比對 V51：

```powershell
python src\compare_v51_redis.py
```

比對 V60：

```powershell
python src\compare_v60_redis.py
```

版本比對腳本從環境變數或 `env/.env.local` 讀取設定，並執行唯讀的 Redis `SCAN` 與 `HGET` 操作，不會清除或修改 Redis 資料。

比對結果會寫入：

```text
result/
  only_in_pickle/  # Pickle 有但 Redis 沒有
  only_in_redis/   # Redis 有但 Pickle 沒有
  error/           # Pickle 或 Redis 記錄的驗證錯誤
```

## 比對兩個 Pickle 檔案

```powershell
python src\compare_two_pickles.py "A.pickle" "B.pickle"
```

可設定浮點容許誤差及最多列出的差異數：

```powershell
python src\compare_two_pickles.py "A.pickle" "B.pickle" --float-tol 1e-9 --max-diffs 50
```

結束碼：

- `0`：內容相同
- `1`：找到差異
- `2`：無法讀取或解析檔案

## 效能與儲存特性比較

比較 Pickle 與 Redis：

```powershell
python src\compare_pickle_redis.py --n 10000
```

比較 Pickle 與 Azure Blob Storage：

```powershell
python src\compare_pickle_azure_blob.py --n 200 --big-count 3 --big-mb 8 --workers 16
```

比較 Redis 與 Azure Blob Storage：

```powershell
python src\compare_redis_azure_blob.py --n 200 --big-count 3 --big-mb 8 --workers 16
```

可用參數：

| 參數 | 說明 |
|---|---|
| `--host` | Redis 主機 |
| `--port` | Redis 連接埠 |
| `--n` | 小記錄筆數 |
| `--big-count` | 大型二進位檔數量 |
| `--big-mb` | 每個大型二進位檔的 MB 數 |
| `--workers` | Azure Blob 並行執行緒數 |
| `--float-tol` | 兩個 Pickle 浮點數的絕對誤差容許值 |
| `--max-diffs` | 最多顯示的 Pickle 差異數 |

## 安全與資料保護

- 腳本會避免刪除 Redis 或 Blob 中既有的資料。
- Redis 效能腳本只操作自己產生的專屬 key，結束後會刪除這些 key。
- Azure 效能腳本只建立並刪除自己產生的暫時容器：
  - `cmp-pickle-xxxx`
  - `cmp-redis-xxxx`
- V50 / V51 / V60 比對腳本只讀取 Redis，不執行寫入或刪除。
- 不要載入不受信任的 Pickle；`pickle.load()` 或 `pickle.loads()` 可能執行任意程式碼。
- 不要把含密碼或 Azure 金鑰的環境檔提交到 Git。
- 如果環境檔曾經提交或密鑰被分享，請立即輪替對應的密碼或連線字串。

## 專案結構

```text
compaire/
├── env/
│   ├── .env.example
│   ├── .env
│   └── .env.dev
├── result/
│   ├── error/
│   ├── only_in_pickle/
│   └── only_in_redis/
├── src/
│   ├── compare_v50_redis.py
│   ├── compare_v51_redis.py
│   ├── compare_v60_redis.py
│   ├── compare_two_pickles.py
│   ├── compare_pickle_redis.py
│   ├── compare_pickle_azure_blob.py
│   ├── compare_redis_azure_blob.py
├── test/
│   ├── integration/
│   │   ├── test_pickle_exists.py
│   │   ├── test_redis_connection.py
│   │   └── test_azure_blob_connection.py
│   └── unit/
├── requirements.txt
└── README.md
```
