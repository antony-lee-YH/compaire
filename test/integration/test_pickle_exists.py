"""Check pickle file paths supplied on the command line or in env/.env.local."""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.config import load_config


def check_file(label: str, file_path: Path) -> bool:
    if not file_path.is_file():
        print(f"{label}: not found or not a file: {file_path}")
        return False

    try:
        with file_path.open("rb") as file:
            if not file.read(1):
                print(f"{label}: file is empty: {file_path}")
                return False
    except OSError as exc:
        print(f"{label}: cannot read file: {type(exc).__name__}: {exc}")
        return False

    print(f"{label}: file exists, is readable, and is not empty: {file_path}")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="Check that pickle files exist and are readable.")
    parser.add_argument("path", nargs="?", help="Check a single file instead of the paths in env/.env.local")
    args = parser.parse_args()

    if args.path:
        success = check_file("File", Path(args.path))
    else:
        config = load_config()
        success = True
        for name in ("VECTOR_PKL_V50", "VECTOR_PKL_V51", "VECTOR_PKL_V60", "VECTOR_PKL_GENIO"):
            path = config.get(name)
            if not path or not path.strip():
                print(f"{name}: path is not set in the environment or env/.env.local")
                success = False
            elif not check_file(name, Path(path)):
                success = False

    print("The pickle content was not loaded or validated.")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
