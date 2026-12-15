import hashlib
import json
import sys

from backend.core.path_conf import ALEMBIC_VERSION_DIR


def main() -> int:
    manifest = ALEMBIC_VERSION_DIR.parent / 'baseline.json'
    frozen_revisions: dict[str, str] = json.loads(manifest.read_text(encoding='utf-8'))['frozen_revisions']
    failed = False
    for name, expected in frozen_revisions.items():
        revision = ALEMBIC_VERSION_DIR / name
        if not revision.is_file():
            print(f'Frozen revision is missing: {name}', file=sys.stderr)
            failed = True
        elif hashlib.sha256(revision.read_bytes()).hexdigest() != expected:
            print(f'Frozen revision has changed: {name}', file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
