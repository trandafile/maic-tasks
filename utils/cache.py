"""utils/cache.py — cache of generated files (PDF, PPTX) per data epoch.

The reads are cached in core/supabase_client.py; building a PDF or a deck is
still seconds of CPU, and several pages built one on EVERY rerun just to put
it behind a download button. `cached_file` builds it once per data epoch
(any write in the app starts a new one) and input signature.
"""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from core import supabase_client as _sc


def _epoch() -> int:
    fn = getattr(_sc, "cache_epoch", None)
    return fn() if fn else 0


@st.cache_data(ttl=getattr(_sc, "CACHE_TTL", 120), max_entries=200, show_spinner=False)
def _build(epoch: int, name: str, signature: str, _fn: Callable[[], object]) -> bytes:
    out = _fn()
    return out.getvalue() if hasattr(out, "getvalue") else bytes(out)


def cached_file(name: str, signature: object, build: Callable[[], object]) -> bytes:
    """Bytes of `build()` (BytesIO or bytes), rebuilt only when the data or
    `signature` (what the file depends on besides the database) change."""
    return _build(_epoch(), name, repr(signature), build)


def refresh_button() -> None:
    """Sidebar button: re-read everything (writes made outside the app)."""
    if st.button("🔄 Refresh data", use_container_width=True,
                 help="Reads everything again from the database. The cache already "
                      "refreshes by itself after every change made in the app."):
        fn = getattr(_sc, "invalidate_cache", None)
        if fn:
            fn()
        st.rerun()
