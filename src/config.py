"""Load the shared application settings without changing the process environment."""

import os
from pathlib import Path

from dotenv import dotenv_values

ENV_FILE = Path(__file__).resolve().parents[1] / "env" / ".env.local" # 若要改連線資訊改這裡
SETTING_NAMES = (
    "VECTOR_PKL_V50",
    "VECTOR_PKL_V51",
    "VECTOR_PKL_V60",
    "VECTOR_PKL_GENIO",
    "REDIS_HOST",
    "REDIS_PORT",
    "REDIS_USERNAME",
    "REDIS_PASSWORD",
    "REDIS_SSL",
    "AZURE_STORAGE_CONNECTION_STRING",
)


def load_config(env_file: Path = ENV_FILE) -> dict[str, str]:
    file_values = dotenv_values(env_file)
    return {
        name: value
        for name in SETTING_NAMES
        if (value := os.environ.get(name, file_values.get(name))) is not None
    }