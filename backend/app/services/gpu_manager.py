"""16 GB VRAM lifecycle utilities ensuring only one heavy AI model occupies GPU memory."""

from __future__ import annotations

import ctypes
import gc
import importlib.util
import logging
import os
import site
import sys
from pathlib import Path

logger = logging.getLogger(__name__)

_REGISTERED_DLL_HANDLES: list[object] = []
_REGISTERED_DLL_DIRS: set[str] = set()


def register_windows_cuda_dll_dirs() -> list[Path]:
    """Register pip-installed NVIDIA / PyTorch CUDA DLL directories on Windows."""
    if os.name != "nt":
        return []

    candidate_roots: list[Path] = []
    for sp in site.getsitepackages():
        candidate_roots.append(Path(sp))
    venv_sp = Path(sys.prefix) / "Lib" / "site-packages"
    if venv_sp not in candidate_roots:
        candidate_roots.append(venv_sp)

    bin_dirs: list[Path] = []
    for root in candidate_roots:
        if not root.exists():
            continue
        nvidia_dir = root / "nvidia"
        if nvidia_dir.is_dir():
            for pkg_bin in nvidia_dir.glob("*/bin"):
                if pkg_bin.is_dir():
                    bin_dirs.append(pkg_bin)
        torch_lib = root / "torch" / "lib"
        if torch_lib.is_dir():
            bin_dirs.append(torch_lib)

    added: list[Path] = []
    current_path = os.environ.get("PATH", "")
    path_parts = [p for p in current_path.split(os.pathsep) if p]

    for d in bin_dirs:
        d_str = str(d.resolve())
        if d_str in _REGISTERED_DLL_DIRS:
            continue
        if hasattr(os, "add_dll_directory"):
            try:
                _REGISTERED_DLL_HANDLES.append(os.add_dll_directory(d_str))
            except OSError:
                pass
        if d_str not in path_parts:
            path_parts.insert(0, d_str)
        _REGISTERED_DLL_DIRS.add(d_str)
        added.append(d)

    if added:
        os.environ["PATH"] = os.pathsep.join(path_parts)

    # Pre-load PyTorch before PyAV / CTranslate2 on Windows so cuDNN RNN symbols
    # resolve from torch/lib instead of being shadowed by third-party DLLs.
    if "torch" not in sys.modules and importlib.util.find_spec("torch") is not None:
        try:
            importlib.import_module("torch")
        except Exception:
            pass

    return added


def cuda_runtime_libraries_ready() -> bool:
    """Verify CUDA BLAS runtime libraries required by CTranslate2 can be loaded."""
    if os.name == "nt":
        register_windows_cuda_dll_dirs()
        for dll_name in ("cublas64_12.dll",):
            try:
                ctypes.WinDLL(dll_name)
            except OSError:
                logger.warning(
                    "CUDA GPU detected, but '%s' is not loadable. Falling back to CPU unless nvidia-cublas-cu12 is installed.",
                    dll_name,
                )
                return False
    return True


def torch_cuda_available() -> bool:
    """Return True if CUDA GPU is available and runtime libraries are loadable."""
    register_windows_cuda_dll_dirs()
    if importlib.util.find_spec("torch") is not None:
        import torch

        if torch.cuda.is_available():
            return True
    if importlib.util.find_spec("ctranslate2") is not None:
        import ctranslate2

        if hasattr(ctranslate2, "get_cuda_device_count") and ctranslate2.get_cuda_device_count() > 0:
            return cuda_runtime_libraries_ready()
    return False


def resolve_compute_device(preferred: str = "auto") -> str:
    """Resolve 'cuda' or 'cpu' without crashing when PyTorch is absent."""
    if preferred in {"cuda", "cpu"}:
        if preferred == "cuda" and not torch_cuda_available():
            return "cpu"
        return preferred
    return "cuda" if torch_cuda_available() else "cpu"


def release_gpu_memory(label: str = "") -> None:
    """Run Python GC and release PyTorch CUDA cached VRAM after unloading a model."""
    gc.collect()
    if importlib.util.find_spec("torch") is not None:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            if hasattr(torch.cuda, "ipc_collect"):
                torch.cuda.ipc_collect()
    if label:
        logger.info("Released GPU/host resources after: %s", label)
