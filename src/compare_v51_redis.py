"""Compare trusted V50, V51, or V60 pickle records against Redis read-only."""
import json
import pickle
import sys
import time
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import numpy as np
import pandas as pd
import redis
from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / "env" / ".env.dev"
RESULT_DIR = Path(__file__).resolve().parents[1] / "result"
VERSIONS = {
    "V50": ("VECTOR_PKL_V50", "aia_intent:"),
    "V51": ("VECTOR_PKL_V51", "onlychat_segments:"),
    "V60": ("VECTOR_PKL_V60", "model_replacement:"),
}


def load_records(
    path: str, prefix: str, version: str, errors: list[dict]
) -> tuple[dict[str, np.ndarray | None], pd.DataFrame]:
    with open(path, "rb") as stream:
        frame = pickle.load(stream)
    if not isinstance(frame, pd.DataFrame):
        raise ValueError(f"{version} pickle must contain a pandas DataFrame")
    if not {"redis_key", "embeddings"}.issubset(frame.columns):
        raise ValueError(f"{version} pickle must contain redis_key and embeddings columns")

    records = {}
    for key, embedding in frame[["redis_key", "embeddings"]].itertuples(index=False, name=None):
        if not isinstance(key, str) or not key.startswith(prefix):
            raise ValueError(f"Invalid redis_key in {version} pickle: {key!r}")
        if key in records:
            raise ValueError(f"Duplicate redis_key in {version} pickle: {key}")
        try:
            vector = np.asarray(embedding, dtype="<f4")
            if vector.ndim != 1 or vector.size == 0:
                raise ValueError("Invalid embedding")
            invalid_indices = np.flatnonzero(~np.isfinite(vector))
            if invalid_indices.size:
                raise ValueError(f"embedding contains NaN or infinity at indices {invalid_indices.tolist()}")
            records[key] = vector
        except (ValueError, TypeError, OverflowError) as exc:
            errors.append({"redis_id": key, "source": "pickle", "error": str(exc)})
            records[key] = None
    return records, frame.set_index("redis_key", drop=False)


def compare(client, records: dict[str, np.ndarray | None], prefix: str, errors: list[dict]):
    redis_keys = set()
    mismatched = set()
    cursor = 0
    while True:
        cursor, batch = client.scan(cursor=cursor, match=f"{prefix}*", count=1000)
        keys = []
        for raw_key in batch:
            key = raw_key.decode("utf-8")
            if not key.startswith(prefix):
                raise ValueError(f"Unexpected Redis key returned by SCAN: {key}")
            if key not in redis_keys:
                redis_keys.add(key)
                keys.append(key)

        if keys:
            with client.pipeline(transaction=False) as pipe:
                for key in keys:
                    pipe.hget(key, "embedding")
                embeddings = pipe.execute(raise_on_error=False)
            for key, value in zip(keys, embeddings, strict=True):
                try:
                    if isinstance(value, redis.ResponseError):
                        raise ValueError(f"Redis HGET failed: {value}")
                    if value is None:
                        raise ValueError("Redis key is missing or has no embedding")
                    if not isinstance(value, bytes) or not value or len(value) % 4:
                        raise ValueError("Invalid Redis embedding")
                    redis_vector = np.frombuffer(value, dtype="<f4")
                    invalid_indices = np.flatnonzero(~np.isfinite(redis_vector))
                    if invalid_indices.size:
                        raise ValueError(f"embedding contains NaN or infinity at indices {invalid_indices.tolist()}")
                    if key in records:
                        vector = records[key]
                        if vector is not None and not np.array_equal(redis_vector, vector):
                            mismatched.add(key)
                except (ValueError, TypeError, OverflowError) as exc:
                    errors.append({"redis_id": key, "source": "redis", "error": str(exc)})
        if cursor == 0:
            break
        time.sleep(0.01)

    pickle_keys = set(records)
    return pickle_keys - redis_keys, redis_keys - pickle_keys, pickle_keys & redis_keys, mismatched


def print_group(title: str, keys: set[str]) -> None:
    print(f"\n{title}: {len(keys)}")
    for key in sorted(keys):
        print(key)


def nullable_string(value) -> str | None:
    if value is None or pd.isna(value):
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8")
    text = str(value)
    return text if text else None


def json_record(key: str, values: dict, version: str, *, is_pickle: bool) -> dict:
    def field(name: str, pickle_name: str | None = None) -> str | None:
        return nullable_string(values.get(pickle_name if is_pickle and pickle_name else name))

    kb_no = field("kb_no")
    if kb_no is not None:
        try:
            numeric_kb_no = Decimal(kb_no)
            if not numeric_kb_no.is_finite() or numeric_kb_no != numeric_kb_no.to_integral_value():
                raise ValueError(f"Invalid kb_no for {key}: {kb_no!r}")
            kb_no = int(numeric_kb_no)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid kb_no for {key}: {kb_no!r}") from exc
    embedding = values.get("embeddings" if is_pickle else "embedding")
    if embedding is None:
        raise ValueError(f"Missing embedding: {key}")
    if is_pickle:
        vector = np.asarray(embedding, dtype=float)
        if vector.ndim != 1 or vector.size == 0:
            raise ValueError(f"Invalid embedding: {key}")
    else:
        if not isinstance(embedding, bytes) or not embedding or len(embedding) % 4:
            raise ValueError(f"Invalid Redis embedding: {key}")
        vector = np.frombuffer(embedding, dtype="<f4")

    invalid_indices = np.flatnonzero(~np.isfinite(vector))
    if invalid_indices.size:
        raise ValueError(f"embedding contains NaN or infinity at indices {invalid_indices.tolist()}")

    return {
        "redis_id": key,
        "kb_no": kb_no if kb_no is not None else 0,
        "website_code": field("website_code"),
        "product_line": field("product_line"),
        "support_type": field("support_type"),
        "hide": field("hide", "redis_hide"),
        "embedding": json.dumps(vector.tolist(), ensure_ascii=False, allow_nan=False),
        "type": field("type", "redis_type"),
        "version": {"V50": "5.0", "V51": "5.1", "V60": "6.0"}[version],
    }


def pickle_only_records(frame: pd.DataFrame, keys: set[str], version: str, errors: list[dict]) -> list[dict]:
    records = []
    for key in sorted(keys):
        try:
            records.append(json_record(key, frame.loc[key].to_dict(), version, is_pickle=True))
        except (ValueError, TypeError, OverflowError) as exc:
            errors.append({"redis_id": key, "source": "pickle", "error": str(exc)})
    return records


def redis_only_records(client, keys: set[str], version: str, errors: list[dict]) -> list[dict]:
    records = []
    ordered_keys = sorted(keys)
    for start in range(0, len(ordered_keys), 500):
        batch = ordered_keys[start:start + 500]
        with client.pipeline(transaction=False) as pipe:
            for key in batch:
                pipe.hgetall(key)
            results = pipe.execute(raise_on_error=False)
        for key, raw in zip(batch, results, strict=True):
            try:
                if isinstance(raw, redis.ResponseError):
                    raise ValueError(f"Redis HGETALL failed: {raw}")
                if not raw:
                    raise ValueError("Redis key disappeared during comparison")
                values = {name.decode("utf-8"): value for name, value in raw.items()}
                records.append(json_record(key, values, version, is_pickle=False))
            except (ValueError, TypeError, OverflowError) as exc:
                errors.append({"redis_id": key, "source": "redis", "error": str(exc)})
    return records


def write_json(path: Path, records: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(records, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def main(version: str = "V51") -> int:
    version = version.upper()
    if version not in VERSIONS:
        raise ValueError(f"Unsupported version: {version}")
    env_key, prefix = VERSIONS[version]
    started_at = datetime.now().astimezone()
    start = time.perf_counter()
    print(f"Started at: {started_at.isoformat(timespec='seconds')}", flush=True)
    cfg = dotenv_values(ENV_FILE)
    path = cfg.get(env_key)
    host = cfg.get("REDIS_HOST")
    port = cfg.get("REDIS_PORT")
    ssl = (cfg.get("REDIS_SSL") or "false").strip().lower()
    if not path or not host or not port:
        raise ValueError(f"Set {env_key}, REDIS_HOST and REDIS_PORT in env/.env.dev")
    if ssl not in {"true", "false", "1", "0", "yes", "no"}:
        raise ValueError("REDIS_SSL must be true or false")
    port_number = int(port)
    if not 1 <= port_number <= 65535:
        raise ValueError("REDIS_PORT must be between 1 and 65535")

    print(f"Loading trusted {version} pickle...", flush=True)
    errors: list[dict] = []
    records, frame = load_records(path, prefix, version, errors)
    loaded_at = time.perf_counter()
    print(f"Pickle load: {loaded_at - start:.2f} seconds", flush=True)
    print(f"{version} records: {len(records)}; scanning Redis {prefix}*", flush=True)
    client = redis.Redis(
        host=host,
        port=port_number,
        username=cfg.get("REDIS_USERNAME") or None,
        password=cfg.get("REDIS_PASSWORD") or None,
        ssl=ssl in {"true", "1", "yes"},
        socket_connect_timeout=5,
        socket_timeout=30,
    )
    try:
        cluster_enabled = client.info("cluster").get("cluster_enabled")
        if cluster_enabled != 0:
            raise ValueError("Redis cluster mode is enabled or unknown; a single-node SCAN may be incomplete")
        scan_start = time.perf_counter()
        only_pickle, only_redis, both, mismatched = compare(client, records, prefix, errors)
        scan_duration = time.perf_counter() - scan_start
        pickle_error_keys = {item["redis_id"] for item in errors if item["source"] == "pickle"}
        redis_error_keys = {item["redis_id"] for item in errors if item["source"] == "redis"}
        pickle_output = pickle_only_records(frame, only_pickle - pickle_error_keys, version, errors)
        redis_output = redis_only_records(client, only_redis - redis_error_keys, version, errors)
    finally:
        client.close()

    version_name = version.lower()
    only_pickle_path = RESULT_DIR / "only_in_pickle" / f"{version_name}_only_in_pickle.json"
    only_redis_path = RESULT_DIR / "only_in_redis" / f"{version_name}_only_in_redis.json"
    error_path = RESULT_DIR / "error" / f"{version_name}_errors.json"
    write_json(error_path, errors)
    write_json(only_pickle_path, pickle_output)
    write_json(only_redis_path, redis_output)
    print(f"Only-pickle records saved to: {only_pickle_path}")
    print(f"Only-Redis records saved to: {only_redis_path}")
    print(f"Record errors: {len(errors)}; details: {error_path}")
    print("Records with source errors are excluded from that source's JSON output.")

    print_group("Only pickle", only_pickle)
    print_group("Only Redis", only_redis)
    print_group("Both", both)
    print_group("Both but embedding differs (float32)", mismatched)
    print("\nRedis SCAN is not a snapshot; concurrent updates may affect the results.")
    print(f"Redis scan and comparison: {scan_duration:.2f} seconds")
    print(f"Finished at: {datetime.now().astimezone().isoformat(timespec='seconds')}")
    print(f"Total time: {time.perf_counter() - start:.2f} seconds")
    return 0


def run(version: str) -> int:
    try:
        return main(version)
    except (OSError, EOFError, pickle.UnpicklingError, ValueError, redis.RedisError) as exc:
        print(f"Comparison failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(run("V51"))
