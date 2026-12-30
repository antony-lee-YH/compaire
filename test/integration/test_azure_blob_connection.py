"""Verify Azure Blob Storage connectivity using env/.env."""
import os
from pathlib import Path

from azure.core.exceptions import AzureError
from azure.storage.blob import BlobServiceClient
from dotenv import load_dotenv


def main() -> int:
    env_file = Path(__file__).resolve().parents[2] / "env" / ".env"
    load_dotenv(env_file)

    connection_string = os.environ.get("AZURE_STORAGE_CONNECTION_STRING")
    if not connection_string:
        print(f"Missing AZURE_STORAGE_CONNECTION_STRING in {env_file}")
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
