import ast
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock


CREATIVE = Path(__file__).resolve().parents[1] / "src-tauri/resources/creative.py"


class CreativeModelTests(unittest.TestCase):
    def setUp(self):
        source = ast.parse(CREATIVE.read_text(encoding="utf-8"))
        source.body = [node for node in source.body if isinstance(node, ast.FunctionDef)
                       and node.name == "local_model_path"]
        self.find_cached_file = Mock()
        self.revision = "a" * 40
        self.model = "owner/creative-model"
        namespace = {
            "Path": Path, "try_to_load_from_cache": self.find_cached_file,
            "model_files": lambda _: (self.revision, ["model.safetensors"]),
            "model_config": lambda _: "config.json",
        }
        exec(compile(source, str(CREATIVE), "exec"), namespace)
        self.local_path = namespace["local_model_path"]

    def test_partial_repository_can_run_from_its_installed_files(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            snapshot = cache / "models--owner--creative-model" / "snapshots" / self.revision
            snapshot.mkdir(parents=True)
            config = snapshot / "config.json"
            config.write_text("{}", encoding="utf-8")
            (snapshot / "model.safetensors").touch()
            self.find_cached_file.return_value = str(config)
            self.assertEqual(self.local_path(self.model, cache), snapshot)
            self.find_cached_file.assert_called_once_with(self.model, "config.json", revision=self.revision, cache_dir=cache)

    def test_missing_model_reports_that_installation_is_needed(self):
        self.find_cached_file.return_value = None
        with self.assertRaisesRegex(ValueError, "Install the selected model"):
            self.local_path(self.model, Path("cache"))
