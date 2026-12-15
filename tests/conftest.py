"""Set isolated configuration before importing the app or database engine."""

import os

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
)
os.environ.setdefault('QARNESS_WEB_TEST_RUN_ID', str(os.getpid()))
