"""Verify Redis connectivity using the settings in env/.env."""
import os
from pathlib import Path

import redis
from dotenv import load_dotenv


def env_bool(name: str, default: str = "false") -> bool:
    value = os.environ.get(name, default).strip().lower()
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    raise ValueError(f"{name} must be true/false")


def main() -> int:
    env_file = Path(__file__).resolve().parents[2] / "env" / ".env"
    load_dotenv(env_file)

    host = os.environ.get("REDIS_HOST")
    port_value = os.environ.get("REDIS_PORT")
    if not host or not port_value:
        print(f"Missing REDIS_HOST or REDIS_PORT in {env_file}")
        return 1

    try:
        port = int(port_value)
        if not 1 <= port <= 65535:
            raise ValueError("REDIS_PORT must be between 1 and 65535")
        use_tls = env_bool("REDIS_SSL")
    except ValueError as exc:
        print(f"Invalid Redis configuration: {exc}")
        return 1

    client = redis.Redis(
        host=host,
        port=port,
        db=0,
        username=os.environ.get("REDIS_USERNAME") or None,
        password=os.environ.get("REDIS_PASSWORD") or None,
        ssl=use_tls,
        socket_connect_timeout=5,
        socket_timeout=5,
    )
    try:
        response = client.ping()
        if response:
            print(f"Redis connection OK: {host}:{port} (TLS: {'on' if use_tls else 'off'})")
            return 0
        print("Redis connection failed: PING did not return PONG")
        return 1
    except redis.exceptions.RedisError as exc:
        print(f"Redis connection failed: {type(exc).__name__}: {exc}")
        return 1
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
