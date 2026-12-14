"""단일 API 프로세스에서 첫 설정 요청에 적용하는 10분 이동 구간."""

from collections import deque
from math import ceil
from time import monotonic

WINDOW_SECONDS = 600
PER_IP_LIMIT = 5
GLOBAL_LIMIT = 30


class SetupRateLimit:
    def __init__(self) -> None:
        self._requests: deque[tuple[float, str]] = deque()

    def admit(self, ip: str) -> int | None:
        """요청을 접수하거나 두 제한을 모두 통과할 때까지 남은 초를 돌려준다."""
        now = monotonic()
        cutoff = now - WINDOW_SECONDS
        while self._requests and self._requests[0][0] <= cutoff:
            self._requests.popleft()

        ip_requests = [at for at, peer in self._requests if peer == ip]
        blocked_until = []
        if len(ip_requests) >= PER_IP_LIMIT:
            blocked_until.append(ip_requests[0] + WINDOW_SECONDS)
        if len(self._requests) >= GLOBAL_LIMIT:
            blocked_until.append(self._requests[0][0] + WINDOW_SECONDS)
        if blocked_until:
            return max(1, ceil(max(blocked_until) - now))

        # 이 메서드는 await 없이 실행되며, 최대 GLOBAL_LIMIT건만 보관한다.
        self._requests.append((now, ip))
        return None
