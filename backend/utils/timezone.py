import zoneinfo

from datetime import UTC, datetime, tzinfo

from backend.core.conf import settings

# https://en.wikipedia.org/wiki/List_of_tz_database_time_zones#List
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
        """Initialize timezone converter"""
        self.tz_info: tzinfo
        if settings.DATETIME_TIMEZONE in _UTC_IDENTIFIERS:
            self.tz_info = UTC
        else:
            self.tz_info = zoneinfo.ZoneInfo(settings.DATETIME_TIMEZONE)

    def now(self) -> datetime:
        """Get current time in the configured timezone"""
        return datetime.now(self.tz_info)


timezone: TimeZone = TimeZone()
