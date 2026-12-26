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
    def emit(self, record: logging.LogRecord) -> None:
        level: str | int
        try:
            level = logger.level(record.levelname).name
        except ValueError:
            level = record.levelno

        frame, depth = inspect.currentframe(), 0
        while frame and (depth == 0 or frame.f_code.co_filename == logging.__file__):
            frame = frame.f_back
            depth += 1

        logger.opt(depth=depth, exception=record.exc_info).log(level, record.getMessage())


def default_formatter(record: Any) -> str:
    record_name = record['name'] or ''
    if record_name.startswith('sqlalchemy'):
        record['message'] = re.sub(r'\s+', ' ', record['message']).strip()

    base_format = settings.LOG_FORMAT if settings.LOG_FORMAT.endswith('\n') else f'{settings.LOG_FORMAT}\n'
    if record.get('exception') is not None:
        base_format += '{exception}\n'

    return base_format


def setup_logging() -> None:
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
        logging.getLogger(name).handlers = []

        if 'uvicorn.access' in name or 'watchfiles.main' in name:
            logging.getLogger(name).propagate = False
        else:
            logging.getLogger(name).propagate = True

    logger.remove()

    def request_id_filter_inner(rec: Any) -> Any:
        rid = get_request_trace_id() or settings.TRACE_ID_LOG_DEFAULT_VALUE
        rec['request_id'] = rid[: settings.TRACE_ID_LOG_LENGTH]
        return rec

    logger.configure(
        handlers=[
            cast(
                'Any',
                {
                    'sink': sys.stdout,
                    'level': settings.LOG_STD_LEVEL,
                    'format': default_formatter,
                    'filter': lambda record: request_id_filter_inner(record),
                    # Docker and deployment logs retain stdout, so tracebacks must omit local variables.
                    'diagnose': False,
                },
            ),
        ],
    )


def set_custom_logfile() -> None:
    if not settings.LOG_FILE_ENABLE:
        return

    os.makedirs(LOG_DIR, exist_ok=True)

    log_access_file = LOG_DIR / settings.LOG_ACCESS_FILENAME
    log_error_file = LOG_DIR / settings.LOG_ERROR_FILENAME

    def compression(filepath: str) -> str:
        filename = filepath.split(os.sep)[-1]
        original_filename = filename.split('.')[0]
        if '-' in original_filename:
            return str(LOG_DIR / f'{original_filename}.log')
        return str(LOG_DIR / f'{original_filename}_{timezone.now().strftime("%Y-%m-%d")}.log')

    log_config: dict[str, Any] = {
        'format': default_formatter,
        'enqueue': True,
        'rotation': '00:00',
        'retention': '7 days',
        'compression': lambda filepath: os.rename(filepath, compression(filepath)),
    }

    logger.add(
        str(log_access_file),
        level=settings.LOG_FILE_ACCESS_LEVEL,
        filter=lambda record: record['level'].no <= 25,
        backtrace=False,
        diagnose=False,
        **log_config,
    )

    logger.add(
        str(log_error_file),
        level=settings.LOG_FILE_ERROR_LEVEL,
        filter=lambda record: record['level'].no >= 30,
        backtrace=False,
        diagnose=False,
        **log_config,
    )


log = logger
