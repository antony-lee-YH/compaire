"""比較 Redis 與 Azure Blob Storage 的差異。

兩邊都用「一筆記錄一個 key / 一個 blob」的方式存放 pickle 後的位元組,確保比較公平。

測試項目:
  A. 小記錄:批次寫入 / 批次讀取 / 隨機讀單筆 / 單筆更新(讀改寫)
  B. 大型二進位:寫入 / 讀取

用法:
  pip install redis azure-storage-blob
  set AZURE_STORAGE_CONNECTION_STRING=<連線字串>   (PowerShell: $env:AZURE_STORAGE_CONNECTION_STRING="...")
  python compare_redis_azure_blob.py [--host 127.0.0.1] [--port 6379] [--n 200] [--workers 16]

沒有 Azure 帳號時可用 Azurite,連線字串填 "UseDevelopmentStorage=true"。
任一邊連不上,該欄顯示 N/A,另一邊照常測試。
Redis 使用資料庫 0 和本次專屬 key 前綴;Azure 只建立並刪除自己的暫時容器 (cmp-redis-xxxx)。
注意:pickle.loads 載入不受信任的資料可執行任意程式碼。
"""
import argparse
import os
import pickle
import statistics
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "env", ".env"))
except ImportError:
    pass

try:
    import redis
except ImportError:
    redis = None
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
    print(f"{'項目':<22}{'redis':>14}{'azure blob':>16}{'blob/redis':>14}")
    print("-" * 66)
    for name, a, b in rows:
        ratio = f"{b / a:.0f}x" if a and b else ""
        print(f"{name:<20}{fmt(a):>14}{fmt(b):>16}{ratio:>14}")


def env_bool(name: str, default: str = "false") -> bool:
    value = os.environ.get(name, default).strip().lower()
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} must be true/false")


def connect_redis(host, port):
    if redis is None:
        print("[略過 Redis] 未安裝 redis 套件 (pip install redis)")
        return None
    try:
        r = redis.Redis(
            host=host,
            port=port,
            db=0,
            ssl=env_bool("REDIS_SSL"),
            username=os.environ.get("REDIS_USERNAME") or None,
            password=os.environ.get("REDIS_PASSWORD") or None,
        )
        r.ping()
        return r
    except redis.exceptions.RedisError as e:
        print(f"[略過 Redis] 連線失敗 ({type(e).__name__})")
        return None


def cleanup_redis_keys(r, prefix, n, big_count):
    keys = [f"{prefix}rec:{i}" for i in range(n)]
    keys.extend(f"{prefix}big:{i}" for i in range(big_count))
    for start in range(0, len(keys), 500):
        r.delete(*keys[start:start + 500])


def connect_azure():
    if BlobServiceClient is None:
        print("[略過 Azure] 未安裝 azure-storage-blob (pip install azure-storage-blob)")
        return None
    conn = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not conn:
        print("[略過 Azure] 未設定環境變數 AZURE_STORAGE_CONNECTION_STRING")
        return None
    try:
        svc = BlobServiceClient.from_connection_string(conn)
        return svc.create_container(f"cmp-redis-{uuid.uuid4().hex[:8]}")
    except Exception as e:
        print(f"[略過 Azure] 無法連線或建立容器: {type(e).__name__}")
        return None


def bench_small(n, r, container, workers, prefix):
    data = {i: make_record(i) for i in range(n)}
    step = max(1, n // 20)
    sample = list(range(0, n, step))
    res = {"redis": dict.fromkeys(("w", "r", "one", "up")),
           "blob": dict.fromkeys(("w", "r", "one", "up"))}

    if r:
        def rd_dump():
            pipe = r.pipeline(transaction=False)
            for i, v in data.items():
                pipe.set(f"{prefix}rec:{i}", pickle.dumps(v, protocol=PROTO), ex=3600)
            pipe.execute()

        def rd_load():
            return [pickle.loads(b) for b in r.mget([f"{prefix}rec:{i}" for i in range(n)])]

        def rd_random():
            for i in sample:
                pickle.loads(r.get(f"{prefix}rec:{i}"))

        def rd_update():
            key = f"{prefix}rec:0"
            for _ in range(20):
                obj = pickle.loads(r.get(key))
                obj["score"] += 1
                r.set(key, pickle.dumps(obj, protocol=PROTO), ex=3600)

        d = res["redis"]
        d["w"], d["r"] = timeit(rd_dump, 3), timeit(rd_load, 3)
        d["one"] = timeit(rd_random) / len(sample)
        d["up"] = timeit(rd_update) / 20

    if container:
        def put(i, obj=None):
            container.get_blob_client(f"rec/{i}.pkl").upload_blob(
                pickle.dumps(data[i] if obj is None else obj, protocol=PROTO), overwrite=True)

        def get(i):
            return pickle.loads(container.get_blob_client(f"rec/{i}.pkl").download_blob().readall())

        def az_dump():
            with ThreadPoolExecutor(workers) as ex:
                list(ex.map(put, range(n)))

        def az_load():
            with ThreadPoolExecutor(workers) as ex:
                return list(ex.map(get, range(n)))

        def az_random():
            for i in sample:
                get(i)

        def az_update():
            for _ in range(5):
                obj = get(0)
                obj["score"] += 1
                put(0, obj)

        d = res["blob"]
        d["w"], d["r"] = timeit(az_dump), timeit(az_load)
        d["one"] = timeit(az_random) / len(sample)
        d["up"] = timeit(az_update) / 5

    a, b = res["redis"], res["blob"]
    print_table(f"A. 小記錄 × {n}(blob 使用 {workers} 執行緒並行)",
                [("批次寫入", a["w"], b["w"]), ("批次讀取", a["r"], b["r"]),
                 ("隨機讀單筆", a["one"], b["one"]), ("單筆更新", a["up"], b["up"])])


def bench_big(count, mb, r, container, workers, prefix):
    blobs = [os.urandom(mb * 1024 * 1024) for _ in range(count)]
    rd_w = rd_r = az_w = az_r = None

    if r:
        def rd_dump():
            for i, b in enumerate(blobs):
                r.set(f"{prefix}big:{i}", b, ex=3600)

        def rd_load():
            return [r.get(f"{prefix}big:{i}") for i in range(count)]

        rd_w, rd_r = timeit(rd_dump), timeit(rd_load)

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

    print_table(f"B. 大型二進位 × {count} 個,每個 {mb} MB",
                [("全部寫入", rd_w, az_w), ("全部讀取", rd_r, az_r)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("REDIS_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("REDIS_PORT", 6379)))
    ap.add_argument("--n", type=int, default=200, help="小記錄筆數(blob 走網路,勿設太大)")
    ap.add_argument("--big-count", type=int, default=3)
    ap.add_argument("--big-mb", type=int, default=8, help="Redis 單值上限 512 MB")
    ap.add_argument("--workers", type=int, default=16)
    args = ap.parse_args()

    r = connect_redis(args.host, args.port)
    container = connect_azure()
    prefix = f"compaire:{uuid.uuid4().hex}:"
    try:
        bench_small(args.n, r, container, args.workers, prefix)
        bench_big(args.big_count, args.big_mb, r, container, args.workers, prefix)
    finally:
        try:
            if container:
                container.delete_container()  # 只刪除本腳本建立的暫時容器
        finally:
            if r:
                cleanup_redis_keys(r, prefix, args.n, args.big_count)

    print("""
== 特性比較 ==
                 Redis                          Azure Blob Storage
儲存媒介         記憶體(可選 RDB/AOF 持久化)  磁碟(多副本冗餘,LRS/ZRS/GRS)
延遲             亞毫秒~數毫秒                  數十~數百毫秒(HTTP/REST)
吞吐模式         高頻小請求                     大檔案、高總吞吐(靠並行)
單筆大小上限     512 MB                         單一 blob 可達數 TiB
容量成本         貴(記憶體)                   便宜(Hot / Cool / Archive 分層)
資料結構         string、hash、list、set、zset  只有位元組(物件儲存)
原子操作         INCR、事務、Lua、Pub/Sub       ETag 條件寫入、Lease 租約
過期 (TTL)       每個 key 可設,到期自動刪除     生命週期規則(以天為單位)
查詢能力         按 key / 結構內查詢            列舉前綴、blob index tags
持久性           預設偏快取,斷電可能掉資料     高耐久性(11 個 9),備份 / 版本 / 軟刪除
存取控制         密碼 / ACL                     Entra ID / RBAC、SAS 暫時授權連結
運維             自行架設或用託管服務           全託管,無伺服器可維運
計費             依節點規格(固定)             依儲存量 + 交易次數 + 出站流量
適合場景         快取、session、計數器、佇列    大型檔案、備份封存、資料湖、靜態內容

經驗法則: 要毫秒級回應、高頻小資料 → Redis;要便宜大量儲存、長期保存 → Blob。
常見搭配: Blob 當資料來源 + Redis 當前端快取。
""")


if __name__ == "__main__":
    main()
