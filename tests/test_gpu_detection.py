import ast
from pathlib import Path
import unittest
from unittest import mock


SOURCE = Path(__file__).resolve().parents[1] / "src-tauri/resources/backend.py"
RUST = Path(__file__).resolve().parents[1] / "src-tauri/src/lib.rs"


def load_functions(*names, initial=None):
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    tree.body = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
    namespace = dict(initial or {})
    exec(compile(tree, str(SOURCE), "exec"), namespace)
    return namespace


class GpuDetection(unittest.TestCase):
    def setUp(self):
        self.namespace = load_functions(
            "devices", "ensure_valid_device", "nvidia_smi_info", "gpu_diagnostics",
            initial={"subprocess": mock.Mock(), "selected_device": "cuda:0"})
        self.devices = self.namespace["devices"]
        self.ensure_valid_device = self.namespace["ensure_valid_device"]

    def test_devices_falls_back_to_cpu_when_torch_has_no_cuda(self):
        fake_torch = mock.Mock()
        fake_torch.cuda.device_count.return_value = 0
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            self.assertEqual(self.devices(), [{"id": "cpu", "name": "پردازندهٔ اصلی (CPU)"}])

    def test_devices_ignores_cuda_probe_errors(self):
        fake_torch = mock.Mock()
        fake_torch.cuda.device_count.side_effect = RuntimeError("Torch not compiled with CUDA enabled")
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            self.assertEqual([item["id"] for item in self.devices()], ["cpu"])

    def test_devices_lists_cuda_when_available(self):
        fake_torch = mock.Mock()
        fake_torch.cuda.device_count.return_value = 1
        fake_torch.cuda.get_device_name.return_value = "NVIDIA GeForce RTX 4070 Ti SUPER"
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            devices = self.devices()
        self.assertEqual(devices[-1], {"id": "cuda:0", "name": "NVIDIA GeForce RTX 4070 Ti SUPER"})

    def test_selected_device_downgrades_when_gpu_disappears(self):
        fake_torch = mock.Mock()
        fake_torch.cuda.device_count.return_value = 0
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            self.ensure_valid_device()
        self.assertEqual(self.namespace["selected_device"], "cpu")

    def test_selected_device_keeps_cuda_when_available(self):
        fake_torch = mock.Mock()
        fake_torch.cuda.device_count.return_value = 1
        fake_torch.cuda.get_device_name.return_value = "NVIDIA GeForce RTX 4070 Ti SUPER"
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            self.ensure_valid_device()
        self.assertEqual(self.namespace["selected_device"], "cuda:0")

    def test_diagnostics_reports_cpu_only_torch(self):
        output = mock.Mock(returncode=0, stdout="NVIDIA GeForce RTX 4070 Ti SUPER, 581.15, 16384\n")
        fake_torch = mock.Mock(__version__="2.16.0+cpu")
        fake_torch.version.cuda = None
        fake_torch.cuda.is_available.return_value = False
        fake_torch.cuda.device_count.return_value = 0
        self.namespace["subprocess"].run.return_value = output
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            info = self.namespace["gpu_diagnostics"]()
        self.assertEqual(info["nvidia_gpu"]["driver"], "581.15")
        self.assertEqual(info["nvidia_gpu"]["vram_mb"], 16384)
        self.assertEqual(info["issue"], "cpu_only_torch")

    def test_diagnostics_reports_driver_mismatch(self):
        output = mock.Mock(returncode=0, stdout="NVIDIA GeForce RTX 4070 Ti SUPER, 535.00, 16384\n")
        fake_torch = mock.Mock(__version__="2.16.0+cu132")
        fake_torch.version.cuda = "13.2"
        fake_torch.cuda.is_available.return_value = False
        fake_torch.cuda.device_count.return_value = 0
        self.namespace["subprocess"].run.return_value = output
        with mock.patch.dict("sys.modules", {"torch": fake_torch}):
            info = self.namespace["gpu_diagnostics"]()
        self.assertEqual(info["issue"], "driver_mismatch")

    def test_nvidia_smi_info_handles_missing_driver(self):
        self.namespace["subprocess"].run.side_effect = FileNotFoundError
        self.assertIsNone(self.namespace["nvidia_smi_info"]())


class TorchIndexSelection(unittest.TestCase):
    def setUp(self):
        self.source = RUST.read_text(encoding="utf-8")

    def test_cuda_builds_use_pytorch_index_not_pypi(self):
        self.assertIn("https://download.pytorch.org/whl/cu132", self.source)
        self.assertIn("https://download.pytorch.org/whl/cu126", self.source)
        self.assertIn("--index-url", self.source)

    def test_cpu_torch_is_replaced_before_reinstall(self):
        self.assertIn("pip\", \"uninstall\", \"-y\", \"torch\"", self.source)

    def test_gpu_status_command_is_registered(self):
        handler = self.source.split("generate_handler![", 1)[1].split("]", 1)[0]
        self.assertIn("gpu_status", handler)

    def test_setup_install_refreshes_cpu_torch_when_gpu_is_present(self):
        install = self.source.split("async fn setup_install", 1)[1].split("struct Backend", 1)[0]
        self.assertIn("torch_cuda_ready", install)
        self.assertIn("torch_cuda_index", install)
