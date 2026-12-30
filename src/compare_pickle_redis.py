"""比較 pickle(本機檔案)與 Redis(記憶體伺服器)的差異。

測試項目:
  1. 單筆資料寫入 / 讀取延遲
  2. 批次(多筆 key)寫入 / 讀取吞吐量
  3. 序列化後大小
  4. 隨機存取單一 key(pickle 必須整檔載入,Redis 直接取)

用法:
  pip install redis
  python compare_pickle_redis.py [--host 127.0.0.1] [--port 6379] [--n 10000]

若連不上 Redis,只會執行 pickle 的部分並提示。
Redis 使用 env/.env 的 TLS/驗證設定和 db 0;每次測試使用專屬 key,不會清空共用資料。
注意:pickle 載入不受信任的檔案可執行任意程式碼,Redis 內存放 pickle 也有同樣風險。
"""
import argparse
import os
import pickle
import statistics
import tempfile
import time
import uuid

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "env", ".env"))
except ImportError:
    pass

try:
    import redis
except ImportError:
    redis = None


def make_record(i: int) -> dict:
    return {
        "id": i,
        "name": f"user_{i}",
        "tags": ["a", "b", "c"],
        "score": i * 1.5,
        "profile": {"city": "Taipei", "active": i % 2 == 0},
    }


def timeit(fn, repeat: int = 1) -> float:
    """回傳執行 fn 的平均秒數。"""
    times = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t0)
    return statistics.mean(times)


def fmt(sec: float) -> str:
    return f"{sec * 1000:10.2f} ms"


def env_bool(name: str, default: str = "false") -> bool:
    value = os.environ.get(name, default).strip().lower()
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} must be true/false")


def connect_redis(host: str, port: int):
    if redis is None:
        print("[略過] 未安裝 redis 套件 (pip install redis)")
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
        print(f"[略過 Redis] 連線失敗 ({type(e).__name__}),只測試 pickle")
        return None


def delete_keys(r, keys: list[str]) -> None:
    for start in range(0, len(keys), 500):
        r.delete(*keys[start:start + 500])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default=os.environ.get("REDIS_HOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("REDIS_PORT", 6379)))
    ap.add_argument("--n", type=int, default=10000, help="資料筆數")
    args = ap.parse_args()

    n = args.n
    data = {f"key:{i}": make_record(i) for i in range(n)}
    prefix = f"compaire:{uuid.uuid4().hex}:"
    redis_data = {f"{prefix}{key}": value for key, value in data.items()}
    path = os.path.join(tempfile.gettempdir(), "compare_data.pkl")
    r = connect_redis(args.host, args.port)

    results = []  # (項目, pickle, redis)

    # ---------- 1. 整包 dump / load ----------
    def pk_dump():
        with open(path, "wb") as f:
            pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)

    def pk_load():
        with open(path, "rb") as f:
            return pickle.load(f)

    pk_w = timeit(pk_dump, 3)
    pk_r = timeit(pk_load, 3)

    rd_w = rd_r = None
    if r:
        def rd_dump():
            pipe = r.pipeline(transaction=False)
            for k, v in redis_data.items():
                pipe.set(k, pickle.dumps(v, protocol=pickle.HIGHEST_PROTOCOL), ex=3600)
            pipe.execute()

        def rd_load():
            keys = list(redis_data.keys())
            return [pickle.loads(b) for b in r.mget(keys)]

        rd_w = timeit(rd_dump, 3)
        rd_r = timeit(rd_load, 3)
    results.append((f"批次寫入 {n} 筆", pk_w, rd_w))
    results.append((f"批次讀取 {n} 筆", pk_r, rd_r))

    # ---------- 2. 隨機讀取單筆 ----------
    m = min(1000, n)
    keys = [f"key:{i * (n // m)}" for i in range(m)]

    def pk_random():
        # pickle 無法只讀一筆,每次都要整檔載入;這裡只量 20 次再換算
        for _ in range(20):
            d = pk_load()
            _ = d[keys[0]]

    pk_one = timeit(pk_random) / 20

    rd_one = None
    if r:
        def rd_random():
            for k in (f"{prefix}{key}" for key in keys):
                pickle.loads(r.get(k))

        rd_one = timeit(rd_random) / m
    results.append(("隨機讀取單筆(平均)", pk_one, rd_one))

    # ---------- 3. 單筆更新 ----------
    def pk_update():
        d = pk_load()
        d["key:0"]["score"] += 1
        with open(path, "wb") as f:
            pickle.dump(d, f, protocol=pickle.HIGHEST_PROTOCOL)

    pk_up = timeit(pk_update, 3)
    rd_up = None
    if r:
        def rd_update():
            key = f"{prefix}key:0"
            for _ in range(100):
                obj = pickle.loads(r.get(key))
                obj["score"] += 1
                r.set(key, pickle.dumps(obj), ex=3600)

        rd_up = timeit(rd_update) / 100
    results.append(("單筆更新(讀改寫)", pk_up, rd_up))

    # ---------- 輸出 ----------
    print(f"\n資料筆數: {n}\n")
    print(f"{'項目':<24}{'pickle':>14}{'redis':>14}{'倍數(pickle/redis)':>22}")
    print("-" * 74)
    for name, a, b in results:
        if b is None:
            print(f"{name:<22}{fmt(a):>14}{'N/A':>14}")
        else:
            print(f"{name:<22}{fmt(a):>14}{fmt(b):>14}{a / b:>20.1f}x")

    size = os.path.getsize(path)
    print(f"\npickle 檔案大小: {size / 1024:.1f} KiB")
    if r:
        try:
            mem = r.info("memory")["used_memory"]
            print(f"redis 使用記憶體: {mem / 1024:.1f} KiB(含伺服器本身開銷)")
        except (KeyError, redis.exceptions.RedisError):
            print("redis 使用記憶體: 無法取得(伺服器未提供 INFO memory)")

    print("""
== 特性比較 ==
                 pickle                       redis
儲存位置         本機檔案(磁碟)             記憶體(可選 RDB/AOF 持久化)
存取方式         整檔載入 / 整檔寫回          依 key 單筆讀寫
多程式共用       不安全,需自行加檔案鎖        原生支援,單執行緒指令為原子操作
跨機器 / 網路    否                           是(TCP)
跨語言           否(Python 專用)            是(字串 / hash / list ... 通用)
過期 (TTL)       無                           EXPIRE 內建
資料型別         任意 Python 物件             字串、hash、list、set、zset 等
安全性           載入惡意檔案可執行程式碼     存 pickle 同樣有風險,建議存 JSON
部署成本         零(標準庫)                 需安裝並維運 Redis 伺服器
適合場景         單機腳本、快取小型結果       共享快取、佇列、session、高頻小資料存取
""")

    if r:
        delete_keys(r, list(redis_data))
    if os.path.exists(path):
        os.remove(path)


if __name__ == "__main__":
    main()
