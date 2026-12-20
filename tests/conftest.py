"""Set isolated configuration before importing the app or database engine."""

import asyncio
import os

from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    import pytest

pytest_plugins = (
    'tests.fixtures.db',
    'tests.fixtures.preview_postgres',
    'tests.fixtures.preview_deploy',
    'tests.fixtures.web',
)

os.environ.update(
    TEST_ENV='true',
    INSTANCE_ID='qarness-web-ci',
    BUILD_COMMIT='test',
    PUBLIC_ORIGIN='',
    WEB_HOST='127.0.0.1',
    DATABASE_HOST='127.0.0.1',
    DATABASE_PORT='59432',
    DATABASE_USER='qarness_web_test',
    DATABASE_PASSWORD='qarness_web_test',
    DATABASE_NAME='qarness_web_test',
    DATABASE_ECHO='false',
    DATABASE_POOL_SIZE='2',
    DATABASE_MAX_OVERFLOW='2',
    S3_ENDPOINT_URL='http://127.0.0.1:59333',
    S3_REGION='us-east-1',
    S3_BUCKET='qarness-web-evidence',
    S3_ACCESS_KEY_ID='qarness-web-loopback',
    S3_SECRET_ACCESS_KEY='qarness-web-loopback-s3',
    LOG_FILE_ENABLE='false',
    MIDDLEWARE_CORS='true',
)
os.environ.setdefault('QARNESS_WEB_TEST_RUN_ID', uuid4().hex[:16])


_template_built = False


def pytest_configure(config: pytest.Config) -> None:
    """Build the run template once, before xdist starts its workers."""
    if (
        hasattr(config, 'workerinput')
        or config.getoption('collectonly')
        or os.environ.get('QARNESS_WEB_TEST_POSTGRES') != '1'
    ):
        return
    from backend.scripts.init_local_evidence import provision
    from tests.support.ci_setup_timing import setup_phase
    from tests.support.database import build_template

    global _template_built
    with setup_phase('S3 evidence marker'):
        provision()
    build_template()
    _template_built = True


def pytest_unconfigure(config: pytest.Config) -> None:
    """Drop the run template after the workers finish."""
    global _template_built
    if hasattr(config, 'workerinput') or not _template_built:
        return
    from tests.support.database import drop_database, template_db_name

    asyncio.run(drop_database(template_db_name()))
    _template_built = False
