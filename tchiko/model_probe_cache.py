"""Session cache for live STT, LLM, and vision ``/v1/models`` probes.

Successful probe results stay valid for the life of a Live Mode session.
Failed endpoints enter a short cooldown backoff so offline services fail
fast (<1ms) instead of stalling every voice turn or partial probe.
"""

from __future__ import annotations

import io
import threading
import urllib.error
import urllib.request
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

_lock = threading.Lock()
_models: Dict[Tuple[str, str], List[str]] = {}
_failures: Dict[Tuple[str, str], float] = {}

_DEFAULT_URLOPEN = urllib.request.urlopen
_pool_lock = threading.Lock()
_http_pool: Any = None


def _cache_key(kind: str, base_url: str) -> Tuple[str, str]:
    return (str(kind or ""), str(base_url or "").rstrip("/"))


def get_cached_models(kind: str, base_url: str) -> Optional[List[str]]:
    """Return cached model ids for ``kind`` + ``base_url``, or ``None`` on a miss."""
    key = _cache_key(kind, base_url)
    with _lock:
        hit = _models.get(key)
        return list(hit) if hit is not None else None


def store_cached_models(kind: str, base_url: str, ids: List[str]) -> None:
    """Remember a successful non-empty ``/v1/models`` result."""
    cleaned = [str(mid).strip() for mid in ids if str(mid).strip()]
    if not cleaned:
        return
    key = _cache_key(kind, base_url)
    with _lock:
        _models[key] = cleaned
        _failures.pop(key, None)


def evict_cached_models(kind: str, base_url: str) -> None:
    """Evict cached model ids for a single ``kind`` + ``base_url`` without affecting others."""
    key = _cache_key(kind, base_url)
    with _lock:
        _models.pop(key, None)


def is_probe_in_backoff(kind: str, base_url: str) -> bool:
    """Return True while ``kind`` + ``base_url`` is cooling down after a failure."""
    key = _cache_key(kind, base_url)
    now = time.monotonic()
    with _lock:
        until = _failures.get(key)
        if until is None:
            return False
        if now >= until:
            _failures.pop(key, None)
            return False
        return True


def store_probe_failure(kind: str, base_url: str, cooldown_sec: float = 10.0) -> None:
    """Temporarily mark ``kind`` + ``base_url`` unreachable for ``cooldown_sec``."""
    ttl = max(0.0, float(cooldown_sec))
    key = _cache_key(kind, base_url)
    with _lock:
        _models.pop(key, None)
        if ttl > 0.0:
            _failures[key] = time.monotonic() + ttl


def clear_probe_failure(kind: str, base_url: str) -> None:
    """Clear any failure backoff for ``kind`` + ``base_url``."""
    key = _cache_key(kind, base_url)
    with _lock:
        _failures.pop(key, None)


def invalidate_model_probe_cache(kind: Optional[str] = None) -> None:
    """Drop cached probes and failure backoffs. ``kind`` limits the clear."""
    with _lock:
        if not kind:
            _models.clear()
            _failures.clear()
            return
        prefix = str(kind)
        for key in [item for item in _models if item[0] == prefix]:
            _models.pop(key, None)
        for key in [item for item in _failures if item[0] == prefix]:
            _failures.pop(key, None)


class _PooledHTTPResponse:
    """Context-managed wrapper around ``urllib3.HTTPResponse`` compatible with ``urlopen`` callers."""

    def __init__(self, resp: Any) -> None:
        self._resp = resp
        self._closed = False

    @property
    def status(self) -> int:
        return int(self._resp.status)

    @property
    def code(self) -> int:
        return int(self._resp.status)

    @property
    def headers(self) -> Any:
        return self._resp.headers

    def read(self, amt: Optional[int] = None) -> bytes:
        import urllib3.exceptions

        try:
            data = self._resp.read(amt)
        except (TimeoutError, urllib3.exceptions.TimeoutError) as exc:
            self.close()
            raise TimeoutError(str(exc)) from exc
        except urllib.error.URLError:
            self.close()
            raise
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            self.close()
            raise urllib.error.URLError(exc) from exc
        if amt is None:
            self.close()
        return data

    def readline(self, size: int = -1) -> bytes:
        import urllib3.exceptions

        try:
            return self._resp.readline() if size == -1 else self._resp.readline(size)
        except (TimeoutError, urllib3.exceptions.TimeoutError) as exc:
            self.close()
            raise TimeoutError(str(exc)) from exc
        except urllib.error.URLError:
            self.close()
            raise
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            self.close()
            raise urllib.error.URLError(exc) from exc

    def __iter__(self) -> Iterator[bytes]:
        import urllib3.exceptions

        try:
            for line in self._resp:
                yield line
        except (TimeoutError, urllib3.exceptions.TimeoutError) as exc:
            self.close()
            raise TimeoutError(str(exc)) from exc
        except urllib.error.URLError:
            self.close()
            raise
        except (urllib3.exceptions.HTTPError, OSError) as exc:
            self.close()
            raise urllib.error.URLError(exc) from exc

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if not self._resp.isclosed():
                # Avoid returning a partially-drained socket to the keep-alive pool.
                self._resp.close()
        finally:
            try:
                self._resp.release_conn()
            except Exception:
                pass

    def __enter__(self) -> "_PooledHTTPResponse":
        return self

    def __exit__(self, *_exc: Any) -> bool:
        self.close()
        return False


def _get_http_pool() -> Any:
    global _http_pool
    if _http_pool is not None:
        return _http_pool
    with _pool_lock:
        if _http_pool is not None:
            return _http_pool
        import urllib3

        _http_pool = urllib3.PoolManager(
            num_pools=16,
            maxsize=8,
            retries=False,
        )
        return _http_pool


def close_http_pool() -> None:
    """Close and reset all pooled HTTP keep-alive connections."""
    global _http_pool
    with _pool_lock:
        pool = _http_pool
        _http_pool = None
    if pool is not None:
        try:
            pool.clear()
        except Exception:
            pass


def pooled_urlopen(
    req: Any,
    timeout: float = 10.0,
    *,
    urlopen_fn: Any = None,
    orig_urlopen: Any = None,
) -> Any:
    """Execute ``req`` via a shared HTTP keep-alive pool unless ``urllib.request.urlopen`` is patched."""
    if urlopen_fn is not None and orig_urlopen is not None and urlopen_fn is not orig_urlopen:
        return urlopen_fn(req, timeout=timeout)
    if urlopen_fn is not None and orig_urlopen is None and urlopen_fn is not _DEFAULT_URLOPEN:
        return urlopen_fn(req, timeout=timeout)

    try:
        pool = _get_http_pool()
    except Exception:
        fn = urlopen_fn or _DEFAULT_URLOPEN
        return fn(req, timeout=timeout)

    if isinstance(req, str):
        method = "GET"
        url = req
        body = None
        headers: Dict[str, str] = {}
    else:
        method = req.get_method()
        url = req.full_url
        body = req.data
        headers = dict(req.header_items())

    import urllib3.exceptions

    try:
        resp = pool.request(
            method,
            url,
            body=body,
            headers=headers,
            timeout=float(timeout),
            preload_content=False,
            retries=False,
        )
    except urllib3.exceptions.TimeoutError as exc:
        raise TimeoutError(str(exc)) from exc
    except (urllib3.exceptions.HTTPError, OSError) as exc:
        raise urllib.error.URLError(exc) from exc

    if resp.status >= 400:
        err_body = b""
        try:
            err_body = resp.read()
        except Exception:
            pass
        finally:
            try:
                if not resp.isclosed():
                    resp.close()
            finally:
                try:
                    resp.release_conn()
                except Exception:
                    pass
        raise urllib.error.HTTPError(
            url,
            resp.status,
            resp.reason or "",
            resp.headers,
            io.BytesIO(err_body),
        )
    return _PooledHTTPResponse(resp)

