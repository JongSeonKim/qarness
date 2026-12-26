import zoneinfo

from datetime import UTC, datetime, tzinfo

from backend.core.conf import settings

_UTC_IDENTIFIERS = frozenset({
    'Etc/UCT',
    'Etc/Universal',
    'Etc/UTC',
    'Etc/Zulu',
    'UCT',
    'Universal',
    'UTC',
    'Zulu',
})


class TimeZone:
    def __init__(self) -> None:
        self.tz_info: tzinfo
        if settings.DATETIME_TIMEZONE in _UTC_IDENTIFIERS:
            self.tz_info = UTC
        else:
            self.tz_info = zoneinfo.ZoneInfo(settings.DATETIME_TIMEZONE)

    def now(self) -> datetime:
        return datetime.now(self.tz_info)


timezone: TimeZone = TimeZone()
