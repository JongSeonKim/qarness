from pathlib import Path

BASE_PATH = Path(__file__).resolve().parent.parent

LOG_DIR = BASE_PATH / 'log'

PROJECT_ROOT = BASE_PATH.parent

ENV_FILE_PATH = BASE_PATH / '.env'

ALEMBIC_VERSION_DIR = BASE_PATH / 'alembic' / 'versions'

FRONTEND_DIST_DIR = PROJECT_ROOT / 'frontend' / 'dist'

# Probes must stay reachable when request slots are exhausted.
PROBE_REQUEST_PATHS = frozenset({'/health', '/health/', '/ready', '/ready/'})
