import sys
import warnings

from tempfile import TemporaryDirectory

from alembic.config import Config
from alembic.script import ScriptDirectory

from backend.core.path_conf import PROJECT_ROOT


def main() -> None:
    config = Config(toml_file=PROJECT_ROOT / 'pyproject.toml')
    scripts = ScriptDirectory.from_config(config)
    # Read source even when an earlier edit had the same timestamp and size.
    previous_cache = sys.pycache_prefix
    # Alembic warns and keeps one entry when files reuse a revision ID.
    with TemporaryDirectory() as cache, warnings.catch_warnings(action='error'):
        sys.pycache_prefix = cache
        try:
            revisions = list(scripts.walk_revisions())
            if len(revisions) == 1 and scripts.get_heads() == ['0001'] and revisions[0].down_revision is None:
                return
        finally:
            sys.pycache_prefix = previous_cache
    raise SystemExit('Before the first production deploy, Alembic must have one head: revision 0001 with no parent.')


if __name__ == '__main__':
    main()
