import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from src.config import ENV_FILE, load_config


def load_script(name: str):
    path = ROOT / "test" / "integration" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ConfigTests(unittest.TestCase):
    def test_environment_overrides_file_without_mutating_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / "settings"
            env_file.write_text(
                "VECTOR_PKL_V50=file.pickle\nREDIS_HOST=file-host\nREDIS_PORT=10000\nREDIS_SSL=true\n"
                "REDIS_PASSWORD=file-secret\nAZURE_STORAGE_CONNECTION_STRING=file-connection\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"REDIS_HOST": "process-host", "REDIS_PASSWORD": ""}, clear=True):
                settings = load_config(env_file)
                self.assertEqual(settings["VECTOR_PKL_V50"], "file.pickle")
                self.assertEqual(settings["REDIS_HOST"], "process-host")
                self.assertEqual(settings["REDIS_PORT"], "10000")
                self.assertEqual(settings["REDIS_SSL"], "true")
                self.assertEqual(settings["REDIS_PASSWORD"], "")
                self.assertEqual(settings["AZURE_STORAGE_CONNECTION_STRING"], "file-connection")
                self.assertNotIn("VECTOR_PKL_V50", os.environ)

    def test_missing_file_uses_environment_and_default_points_to_local(self):
        self.assertEqual(ENV_FILE, ROOT / "env" / ".env.local")
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {"VECTOR_PKL_GENIO": "genio.pickle"}, clear=True):
                self.assertEqual(load_config(Path(directory) / "missing"), {"VECTOR_PKL_GENIO": "genio.pickle"})


class IntegrationScriptTests(unittest.TestCase):
    def test_pickle_check_uses_config_and_rejects_missing_paths(self):
        module = load_script("test_pickle_exists")
        settings = {name: "data.pickle" for name in (
            "VECTOR_PKL_V50", "VECTOR_PKL_V51", "VECTOR_PKL_V60", "VECTOR_PKL_GENIO"
        )}
        with patch.object(module, "load_config", return_value=settings), \
             patch.object(module, "check_file", return_value=True) as check, \
             patch.object(sys, "argv", ["test_pickle_exists.py"]), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 0)
            self.assertEqual(check.call_count, 4)
        settings["VECTOR_PKL_GENIO"] = " "
        with patch.object(module, "load_config", return_value=settings), \
             patch.object(module, "check_file", return_value=True), \
             patch.object(sys, "argv", ["test_pickle_exists.py"]), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(module.main(), 1)
            self.assertIn("VECTOR_PKL_GENIO: path is not set", output.getvalue())

    def test_pickle_explicit_path_does_not_load_config(self):
        module = load_script("test_pickle_exists")
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.pickle"
            path.write_bytes(b"x")
            with patch.object(module, "load_config") as load, \
                 patch.object(sys, "argv", ["test_pickle_exists.py", str(path)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(module.main(), 0)
                load.assert_not_called()
            path.write_bytes(b"")
            with patch.object(sys, "argv", ["test_pickle_exists.py", str(path)]), \
                 contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(module.main(), 1)

    def test_redis_check_uses_config_and_validates_ssl(self):
        module = load_script("test_redis_connection")
        settings = {"REDIS_HOST": "localhost", "REDIS_PORT": "1234", "REDIS_SSL": "yes"}
        client = Mock()
        client.ping.return_value = True
        with patch.object(module, "load_config", return_value=settings), \
             patch.object(module.redis, "Redis", return_value=client) as redis_client, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 0)
            self.assertTrue(redis_client.call_args.kwargs["ssl"])
            client.close.assert_called_once()
        settings["REDIS_SSL"] = "invalid"
        with patch.object(module, "load_config", return_value=settings), \
             patch.object(module.redis, "Redis") as redis_client, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 1)
            redis_client.assert_not_called()

    def test_azure_check_uses_config_and_reports_missing_value(self):
        module = load_script("test_azure_blob_connection")
        client = Mock()
        with patch.object(module, "load_config", return_value={"AZURE_STORAGE_CONNECTION_STRING": "connection"}), \
             patch.object(module.BlobServiceClient, "from_connection_string", return_value=client) as factory, \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 0)
            factory.assert_called_once_with("connection")
            client.close.assert_called_once()
        with patch.object(module, "load_config", return_value={}), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(module.main(), 1)


if __name__ == "__main__":
    unittest.main()
