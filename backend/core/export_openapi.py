"""Print the controller's OpenAPI document to stdout without starting the server."""

import json
import sys

from backend.core.registrar import register_app


def main() -> None:
    json.dump(register_app().openapi(), sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
