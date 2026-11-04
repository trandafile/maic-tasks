"""core/supabase_client.py — the shared Supabase client.

Credentials are looked up in this order:

1. environment variables ``SUPABASE_URL`` / ``SUPABASE_KEY`` — used by the
   GitHub Actions cron, which has no Streamlit runtime;
2. ``st.secrets`` — used by the app locally and on Streamlit Cloud.

Streamlit is imported lazily, so headless scripts (scripts/*.py) can import
this module without Streamlit installed or running.
"""

import os

from supabase import create_client, Client


def _from_streamlit_secrets() -> tuple[str | None, str | None]:
    """Read the secrets, tolerating every way this can fail off-Streamlit.

    Touching st.secrets without a secrets.toml raises (and it is *not* a
    KeyError), so the whole lookup is guarded rather than the key access.
    """
    try:
        import streamlit as st
        return st.secrets.get("SUPABASE_URL"), st.secrets.get("SUPABASE_KEY")
    except Exception:
        return None, None


def get_supabase_client() -> Client:
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_KEY")

    if not (url and key):
        s_url, s_key = _from_streamlit_secrets()
        url = url or s_url
        key = key or s_key

    if not url or not key:
        msg = (
            "Supabase credentials not found. Set SUPABASE_URL and SUPABASE_KEY "
            "in .streamlit/secrets.toml, or as environment variables."
        )
        try:
            import streamlit as st
            st.error(msg)
            st.stop()
        except Exception:
            pass
        raise RuntimeError(msg)

    return create_client(url, key)


# ── Read cache ────────────────────────────────────────────────────────────────
# Every click reran every query of the page in sequence (Dashboard ~16-18
# round trips to Supabase, Projects ~12, admin Reports 40+). Inside the
# Streamlit app the client below is wrapped: SELECTs are served from
# `st.cache_data`, keyed by (epoch, table, the exact query chain); ANY write
# made through it (insert/update/upsert/delete/rpc) moves the epoch on, so
# after a change every page reads fresh data — tables touched by FK cascades
# and triggers included. The TTL only bounds writes made OUTSIDE the app
# (the GitHub Actions cron, the SQL Editor): at most CACHE_TTL seconds, or
# «🔄 Refresh data» in the sidebar. Outside Streamlit (cron scripts) the raw
# client is used.

import time
from types import SimpleNamespace

CACHE_TTL = 120
_EPOCH = [time.time_ns()]          # new at every start / module reload
_WRITES = {"insert", "update", "upsert", "delete"}


def invalidate_cache() -> None:
    """Make every cached read stale (called after each write)."""
    _EPOCH[0] += 1


def cache_epoch() -> int:
    """Current data epoch: changes at every write made through the app."""
    return _EPOCH[0]


def _cached_select():
    import streamlit as st

    @st.cache_data(ttl=CACHE_TTL, max_entries=5000, show_spinner=False)
    def run(epoch: int, key: str, _builder) -> tuple:
        res = _builder.execute()
        return getattr(res, "data", None), getattr(res, "count", None)

    return run


class _Chain:
    """Wraps a postgrest request builder and records the call chain, so a
    SELECT can be identified (cache key) and a write can clear the cache."""

    def __init__(self, real, table: str, calls: tuple, client: "_CachingClient"):
        self._real, self._table, self._calls, self._client = real, table, calls, client

    def __getattr__(self, name):
        attr = getattr(self._real, name)
        if not callable(attr):          # e.g. `.not_` (a property)
            return _Chain(attr, self._table, self._calls + ((name,),), self._client)

        def call(*args, **kwargs):
            out = attr(*args, **kwargs)
            rec = (name, repr(args), repr(sorted(kwargs.items())))
            return _Chain(out, self._table, self._calls + (rec,), self._client)
        return call

    def execute(self):
        verbs = {c[0] for c in self._calls}
        if verbs & _WRITES or "select" not in verbs:
            try:
                return self._real.execute()
            finally:
                invalidate_cache()
        key = repr((self._table, self._calls))
        data, count = self._client._run(_EPOCH[0], key, self._real)
        return SimpleNamespace(data=data, count=count)


class _CachingClient:
    def __init__(self, real):
        self._realclient = real
        self._run = _cached_select()

    def table(self, name: str):
        return _Chain(self._realclient.table(name), name, (), self)

    from_ = table

    def rpc(self, *args, **kwargs):
        # an RPC may write: run it uncached and invalidate afterwards
        class _Rpc:
            def __init__(self, real):
                self._real = real

            def __getattr__(self, n):
                attr = getattr(self._real, n)
                if not callable(attr):
                    return _Rpc(attr)
                return lambda *a, **k: _Rpc(attr(*a, **k))

            def execute(self):
                try:
                    return self._real.execute()
                finally:
                    invalidate_cache()
        return _Rpc(self._realclient.rpc(*args, **kwargs))

    def __getattr__(self, name):       # auth, storage, … unchanged
        return getattr(self._realclient, name)


def _in_streamlit() -> bool:
    try:
        from streamlit import runtime
        return runtime.exists()
    except Exception:
        return False


_raw = get_supabase_client()
supabase = _CachingClient(_raw) if _in_streamlit() else _raw
