"""Verify Azure Blob Storage connectivity using env/.env.local."""
import sys
from pathlib import Path

from azure.core.exceptions import AzureError
from azure.storage.blob import BlobServiceClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.config import load_config


def main() -> int:
    connection_string = load_config().get("AZURE_STORAGE_CONNECTION_STRING")
    if not connection_string:
        print("Missing AZURE_STORAGE_CONNECTION_STRING in the environment or env/.env.local")
        return 1

    client = None
    try:
        client = BlobServiceClient.from_connection_string(connection_string)
        client.get_service_properties()
        print("Azure Blob Storage connection OK.")
        return 0
    except (AzureError, ValueError) as exc:
        print(f"Azure Blob Storage connection failed: {type(exc).__name__}: {exc}")
        return 1
    finally:
        if client is not None:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
