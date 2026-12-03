"""Re-export of the RouterOS REST mock from staysuite-connect, so both test suites share one emulator."""
import importlib.util
from pathlib import Path

_p = Path(__file__).resolve().parents[2] / "staysuite-connect" / "tests" / "mock_router.py"
_spec = importlib.util.spec_from_file_location("zc_mock_router", _p)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
MockRouter = _mod.MockRouter
