"""TimeSlot — a stateless, self-hostable timezone toolkit.

The package is intentionally small and depends only on ``fastapi``, ``uvicorn``
and the Python standard library.  Nothing here performs network I/O, and no
module keeps per-user state: every request is answered purely from its own
input plus the system IANA timezone database.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "1.0.0"
