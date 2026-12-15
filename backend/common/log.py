import inspect
import logging
import os
import re
import sys

from typing import Any, cast

from loguru import logger

from backend.core.conf import settings
from backend.core.path_conf import LOG_DIR
from backend.utils.timezone import timezone
from backend.utils.trace_id import get_request_trace_id


class InterceptHandler(logging.Handler):
    """
    A log interceptor handler used to redirect standard library logs to Loguru.

    Reference: https://loguru.readthedocs.io/en/stable/overview.html#entirely-compatible-with-standard-logging
    """

    def emit(self, record: logging.LogRecord) -> None:
        # Retrieve the corresponding Loguru level (if it exists)
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        # Find the caller that logged the message
        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def default_formatter(record: Any) -> str:
    """Default log formatter"""

    # Rewrite SQLAlchemy echo output

    # https://github.com/sqlalchemy/sqlalchemy/discussions/12791

    record_name = record['name'] or ''
    if record_name.startswith('sqlalchemy'):
        record['message'] = re.sub(r'\s+', ' ', record['message']).strip()

    base_format = settings.LOG_FORMAT if settings.LOG_FORMAT.endswith('\n') else f'{settings.LOG_FORMAT}\n'
    if record.get('exception') is not None:
        base_format += '{exception}\n'

    return base_format


def setup_logging() -> None:
    """Setting up a log handler

    References:

    - https://github.com/benoitc/gunicorn/issues/1572#issuecomment-638391953

    - https://github.com/pawamoy/pawamoy.github.io/issues/17
    """
    intercept = InterceptHandler()
    # Storage SDK debug records can contain signed request headers.
    intercept.addFilter(
        lambda record: (
            record.levelno >= logging.WARNING
            or record.name.partition('.')[0] not in {'botocore', 'boto3', 'urllib3', 's3transfer'}
        )
    )
    logging.root.handlers = [intercept]
    logging.root.setLevel(settings.LOG_STD_LEVEL)

    for name in logging.root.manager.loggerDict.keys():
        # Clear all default log handlers
        logging.getLogger(name).handlers = []

        # Set the log propagation rules
        if 'uvicorn.access' in name or 'watchfiles.main' in name:
            logging.getLogger(name).propagate = False
        else:
            logging.getLogger(name).propagate = True

        # Debug log handlers
        # logging.debug(f'{logging.getLogger(name)}, {logging.getLogger(name).propagate}')

    # Remove default handler
    logger.remove()

    # request_id filter
    def request_id_filter_inner(rec: Any) -> Any:
        rid = get_request_trace_id() or settings.TRACE_ID_LOG_DEFAULT_VALUE
        rec['request_id'] = rid[: settings.TRACE_ID_LOG_LENGTH]
        return rec

    # Configure the loguru processor
    logger.configure(
        handlers=[
            cast(
                'Any',
                {
                    'sink': sys.stdout,
                    'level': settings.LOG_STD_LEVEL,
                    'format': default_formatter,
                    'filter': lambda record: request_id_filter_inner(record),
                    # stdout is what `docker logs` and the deploy run record keep, so tracebacks
                    # there must not carry the values of local variables.
                    'diagnose': False,
                },
            ),
        ],
    )


def set_custom_logfile() -> None:
    """Set a custom log file"""
    if not settings.LOG_FILE_ENABLE:
        return

    os.makedirs(LOG_DIR, exist_ok=True)

    # log files
    log_access_file = LOG_DIR / settings.LOG_ACCESS_FILENAME
    log_error_file = LOG_DIR / settings.LOG_ERROR_FILENAME

    # Log compression callback
    def compression(filepath: str) -> str:
        filename = filepath.split(os.sep)[-1]
        original_filename = filename.split('.')[0]
        if '-' in original_filename:
            return str(LOG_DIR / f'{original_filename}.log')
        return str(LOG_DIR / f'{original_filename}_{timezone.now().strftime("%Y-%m-%d")}.log')

    # Common log file configuration
    # https://loguru.readthedocs.io/en/stable/api/logger.html#loguru._logger.Logger.add
    log_config: dict[str, Any] = {
        'format': default_formatter,
        'enqueue': True,
        'rotation': '00:00',
        'retention': '7 days',
        'compression': lambda filepath: os.rename(filepath, compression(filepath)),
    }

    # Standard output file
    logger.add(
        str(log_access_file),
        level=settings.LOG_FILE_ACCESS_LEVEL,
        filter=lambda record: record['level'].no <= 25,
        backtrace=False,
        diagnose=False,
        **log_config,
    )

    # Standard error file
    logger.add(
        str(log_error_file),
        level=settings.LOG_FILE_ERROR_LEVEL,
        filter=lambda record: record['level'].no >= 30,
        backtrace=False,
        diagnose=False,
        **log_config,
    )


# Create logger instance
log = logger
