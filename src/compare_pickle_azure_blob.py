"""比較 pickle(本機檔案)與 Azure Blob Storage 的差異。

測試項目:
  A. 整包資料:pickle 檔 vs 單一 blob(整包上傳 / 下載)
  B. 每筆記錄一個 blob:批次上傳 / 批次下載(多執行緒)/ 隨機讀單筆 / 單筆更新
  C. 大型二進位:上傳 / 下載

用法:
  pip install azure-storage-blob
  set AZURE_STORAGE_CONNECTION_STRING=<連線字串>      (PowerShell: $env:AZURE_STORAGE_CONNECTION_STRING="...")
  python compare_pickle_azure_blob.py [--n 200] [--big-count 3] [--big-mb 8] [--workers 16]

連線字串只從環境變數讀取,不會寫進檔案或印出。
本機沒有 Azure 帳號時,可用 Azurite 模擬器,連線字串用 "UseDevelopmentStorage=true"。
沒有連線字串或沒裝套件時,只會執行 pickle 的部分。
腳本只會建立並刪除自己產生的暫時容器(名稱 cmp-pickle-xxxx),不會動到既有容器。
注意:pickle.loads 載入不受信任的資料可執行任意程式碼,blob 內存 pickle 同樣有風險。
"""
import argparse
import os
import pickle
import statistics
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "env", ".env"))
except ImportError:
    pass

try:
    from azure.storage.blob import BlobServiceClient
except ImportError:
    BlobServiceClient = None

PROTO = pickle.HIGHEST_PROTOCOL


def make_record(i: int) -> dict:
    return {
        "id": i,
        "name": f"user_{i}",
        "tags": ["a", "b", "c"],
        "score": i * 1.5,
        "profile": {"city": "Taipei", "active": i % 2 == 0},
    }


def timeit(fn, repeat: int = 1) -> float:
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return statistics.mean(times)


def fmt(sec) -> str:
    return "N/A" if sec is None else f"{sec * 1000:.2f} ms"


def print_table(title, rows):
    print(f"\n{title}")
    print(f"{'項目':<22}{'pickle':>14}{'azure blob':>16}{'blob/pickle':>14}")
    print("-" * 66)
    for name, a, b in rows:
        ratio = f"{b / a:.0f}x" if a and b else ""
        print(f"{name:<20}{fmt(a):>14}{fmt(b):>16}{ratio:>14}")


def connect():
    if BlobServiceClient is None:
        print("[略過 Azure] 未安裝 azure-storage-blob (pip install azure-storage-blob)")
        return None, None
    conn = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not conn:
        print("[略過 Azure] 未設定環境變數 AZURE_STORAGE_CONNECTION_STRING")
        return None, None
    try:
        svc = BlobServiceClient.from_connection_string(conn)
        name = f"cmp-pickle-{uuid.uuid4().hex[:8]}"
        container = svc.create_container(name)
        return svc, container
    except Exception as e:  # 連線 / 驗證失敗
        print(f"[略過 Azure] 無法連線或建立容器: {type(e).__name__}")
        return None, None


def bench_whole(data, container, tmp):
    """A. 整包資料。"""
    pk_path = os.path.join(tmp, "whole.pkl")

    def pk_dump():
        with open(pk_path, "wb") as f:
            pickle.dump(data, f, protocol=PROTO)

    def pk_load():
        with open(pk_path, "rb") as f:
            return pickle.load(f)

    pk_w, pk_r = timeit(pk_dump, 3), timeit(pk_load, 3)
    az_w = az_r = None
    if container:
        bc = container.get_blob_client("whole.pkl")

        def az_dump():
            bc.upload_blob(pickle.dumps(data, protocol=PROTO), overwrite=True)

        def az_load():
            return pickle.loads(bc.download_blob().readall())

        az_w, az_r = timeit(az_dump, 3), timeit(az_load, 3)

    print_table(f"A. 整包資料(1 個檔 / 1 個 blob,{len(data)} 筆記錄)",
                [("寫入 / 上傳", pk_w, az_w), ("讀取 / 下載", pk_r, az_r)])
    print(f"序列化後大小: {os.path.getsize(pk_path) / 1024:.1f} KiB")


def bench_per_record(data, container, tmp, workers):
    """B. 每筆記錄一個 blob;pickle 對照組仍是單一檔案。"""
    n = len(data)
    pk_path = os.path.join(tmp, "rec.pkl")
    with open(pk_path, "wb") as f:
        pickle.dump(data, f, protocol=PROTO)

    def pk_dump():
        with open(pk_path, "wb") as f:
            pickle.dump(data, f, protocol=PROTO)

    def pk_load():
        with open(pk_path, "rb") as f:
            return pickle.load(f)

    def pk_random():
        for _ in range(20):
            _ = pk_load()[n // 2]

    def pk_update():
        d = pk_load()
        d[0]["score"] += 1
        with open(pk_path, "wb") as f:
            pickle.dump(d, f, protocol=PROTO)

    pk_w = timeit(pk_dump, 3)
    pk_r = timeit(pk_load, 3)
    pk_one = timeit(pk_random) / 20
    pk_up = timeit(pk_update, 3)

    az = dict.fromkeys(("w", "r", "one", "up"))
    if container:
        names = [f"rec/{i}.pkl" for i in range(n)]

        def put(i):
            container.get_blob_client(names[i]).upload_blob(
                pickle.dumps(data[i], protocol=PROTO), overwrite=True)

        def get(i):
            return pickle.loads(container.get_blob_client(names[i]).download_blob().readall())

        def az_dump():
            with ThreadPoolExecutor(workers) as ex:
                list(ex.map(put, range(n)))

        def az_load():
            with ThreadPoolExecutor(workers) as ex:
                return list(ex.map(get, range(n)))

        def az_random():
            for i in range(0, n, max(1, n // 20)):
                get(i)

        def az_update():
            for _ in range(5):
                obj = get(0)
                obj["score"] += 1
                container.get_blob_client(names[0]).upload_blob(
                    pickle.dumps(obj, protocol=PROTO), overwrite=True)

        az["w"] = timeit(az_dump)
        az["r"] = timeit(az_load)
        az["one"] = timeit(az_random) / len(range(0, n, max(1, n // 20)))
        az["up"] = timeit(az_update) / 5

    print_table(f"B. 每筆記錄一個 blob × {n}(多執行緒 {workers})",
                [("批次寫入", pk_w, az["w"]), ("批次讀取", pk_r, az["r"]),
                 ("隨機讀單筆", pk_one, az["one"]), ("單筆更新", pk_up, az["up"])])


def bench_big(count, mb, container, tmp, workers):
    """C. 大型二進位。"""
    blobs = [os.urandom(mb * 1024 * 1024) for _ in range(count)]
    pk_path = os.path.join(tmp, "big.pkl")

    def pk_dump():
        with open(pk_path, "wb") as f:
            pickle.dump(blobs, f, protocol=PROTO)

    def pk_load():
        with open(pk_path, "rb") as f:
            return pickle.load(f)

    pk_w, pk_r = timeit(pk_dump, 2), timeit(pk_load, 2)
    az_w = az_r = None
    if container:
        def put(i):
            container.get_blob_client(f"big/{i}.bin").upload_blob(blobs[i], overwrite=True)

        def get(i):
            return container.get_blob_client(f"big/{i}.bin").download_blob().readall()

        def az_dump():
            with ThreadPoolExecutor(workers) as ex:
                list(ex.map(put, range(count)))

        def az_load():
            with ThreadPoolExecutor(workers) as ex:
                return list(ex.map(get, range(count)))

        az_w, az_r = timeit(az_dump), timeit(az_load)

    print_table(f"C. 大型二進位 × {count} 個,每個 {mb} MB",
                [("全部寫入 / 上傳", pk_w, az_w), ("全部讀取 / 下載", pk_r, az_r)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=200, help="小記錄筆數(每筆一個 blob,網路慢,勿設太大)")
    ap.add_argument("--big-count", type=int, default=3)
    ap.add_argument("--big-mb", type=int, default=8)
    ap.add_argument("--workers", type=int, default=16)
    args = ap.parse_args()

    svc, container = connect()
    data = {i: make_record(i) for i in range(args.n)}
    try:
        with tempfile.TemporaryDirectory() as tmp:
            bench_whole(data, container, tmp)
            bench_per_record(data, container, tmp, args.workers)
            bench_big(args.big_count, args.big_mb, container, tmp, args.workers)
    finally:
        if container:
            container.delete_container()  # 只刪除本腳本建立的暫時容器

    print("""
== 特性比較 ==
                 pickle 本機檔案                Azure Blob Storage
儲存位置         本機磁碟                       雲端(多副本,LRS/ZRS/GRS 可選)
延遲             微秒~毫秒                      每次請求數十~數百毫秒(網路往返)
存取方式         整檔載入 / 整檔寫回            依 blob 名稱單筆讀寫,支援 Range 讀取部分內容
多機器共用       否                             是,任何有網路與權限的服務皆可存取
並行寫入         不安全,需自行加檔案鎖         ETag 條件寫入(樂觀鎖)、Lease 租約鎖
容量             受限於本機磁碟 / 記憶體        單一 blob 可達數 TiB,帳戶容量近乎無限
耐久性 / 備份    自行處理                       內建冗餘、版本控制、軟刪除、快照
存取控制         檔案系統權限                   Entra ID / RBAC、SAS 暫時授權連結、公開 / 私有
生命週期         自行清理                       Hot / Cool / Archive 分層與自動刪除規則
資料型別         任意 Python 物件               只是位元組;內容要自己序列化(pickle / JSON / 原始檔)
跨語言           否                             是(blob 內若為 JSON、Parquet、原始檔)
安全性           載入惡意檔案可執行程式碼       blob 內存 pickle 同樣有風險,且檔案可能被他人寫入
成本             免費                           儲存費 + 交易次數費 + 出站流量費
適合場景         單機腳本、暫存結果             跨機器共享、備份封存、大型檔案、需權限控管
""")


if __name__ == "__main__":
    main()
