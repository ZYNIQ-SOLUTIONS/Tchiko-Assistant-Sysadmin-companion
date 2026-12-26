"""Pytest global isolation fixtures for Tchiko Assistant test suite."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterator, Optional

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _reset_probe_caches() -> None:
    try:
        from tchiko.model_probe_cache import invalidate_model_probe_cache

        invalidate_model_probe_cache()
    except Exception:
        pass
    try:
        from tchiko.noca_live import invalidate_noca_probe_cache

        invalidate_noca_probe_cache()
    except Exception:
        pass
    try:
        from tchiko.gemini_speech import reset_gemini_speech_backoff

        reset_gemini_speech_backoff()
    except Exception:
        pass


@pytest.fixture(autouse=True)
def _isolate_global_test_state() -> Iterator[None]:
    """Restore env_store binding, clear probe caches, and protect repo antigravity.yaml."""
    from tchiko import config_manager, env_store

    orig_store_dir = env_store.active_store_dir()
    yaml_path = config_manager.REPO_ANTIGRAVITY_YAML_PATH
    had_yaml = yaml_path.exists()
    before_yaml: Optional[bytes] = yaml_path.read_bytes() if had_yaml else None

    _reset_probe_caches()
    try:
        yield
    finally:
        _reset_probe_caches()
        try:
            env_store.bind_store_dir(orig_store_dir)
        except Exception:
            pass

        if had_yaml:
            after_yaml = yaml_path.read_bytes() if yaml_path.exists() else None
            if after_yaml != before_yaml and before_yaml is not None:
                yaml_path.write_bytes(before_yaml)
                raise AssertionError(
                    f"Test unexpectedly mutated repo {yaml_path}; restored original bytes."
                )
        elif yaml_path.exists():
            yaml_path.unlink()
            raise AssertionError(f"Test unexpectedly created repo {yaml_path}; removed.")
