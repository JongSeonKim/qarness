"""Bounded in-memory request body hashes for PC control replays."""

from collections import OrderedDict

from backend.common.daemon_contract import RECENT_REQUESTS_PER_SESSION


class RecentRequests:
    """Remember the latest request bodies by request ID for each negotiated session."""

    def __init__(
        self,
        *,
        per_session: int = RECENT_REQUESTS_PER_SESSION,
        sessions: int = 256,
    ) -> None:
        self._per_session = per_session
        self._sessions = sessions
        self._entries: OrderedDict[str, OrderedDict[str, bytes]] = OrderedDict()

    def conflict(self, session_id: str, request_id: str, body_hash: bytes) -> bool:
        """Return whether the session already saw this request ID with a different body."""
        entries = self._entries.get(session_id)
        if entries is None:
            return False
        stored = entries.get(request_id)
        return stored is not None and stored != body_hash

    def record(self, session_id: str, request_id: str, body_hash: bytes) -> None:
        """Record a request body and keep only the recent entries for the session."""
        entries = self._entries.get(session_id)
        if entries is None:
            entries = OrderedDict()
            self._entries[session_id] = entries
            self._entries.move_to_end(session_id)
            while len(self._entries) > self._sessions:
                self._entries.popitem(last=False)
        else:
            self._entries.move_to_end(session_id)
        entries[request_id] = body_hash
        entries.move_to_end(request_id)
        while len(entries) > self._per_session:
            entries.popitem(last=False)

    def start_session(self, session_id: str, request_id: str, body_hash: bytes) -> None:
        """Start a fresh request memory for a newly negotiated session."""
        self._entries.pop(session_id, None)
        self.record(session_id, request_id, body_hash)
