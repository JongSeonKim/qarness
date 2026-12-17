import argparse
import asyncio
import logging
import sys

from .server import serve
from .settings import ConfigurationError, configure_key, https_origin


class AuthorParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.exit(2, 'Invalid command arguments. Run qarness-author-mcp --help.\n')


def main() -> None:
    parser = AuthorParser(prog='qarness-author-mcp', description='Connect qarness author tools over stdio.')
    parser.add_argument(
        'command', choices=('serve', 'configure'), help='Run the MCP server or register a personal key.'
    )
    parser.add_argument('--origin', required=True, help='Canonical HTTPS origin of the qarness controller.')
    args = parser.parse_args()
    # Vendor protocol and credential-store logs must not echo user or upstream data.
    logging.disable(logging.CRITICAL)
    try:
        origin = https_origin(args.origin)
        if args.command == 'configure':
            configure_key(origin)
            sys.stderr.write('Author key saved.\n')
        else:
            asyncio.run(serve(origin))
    except ConfigurationError as exc:
        parser.exit(2, f'{exc}\n')
    except KeyboardInterrupt:
        parser.exit(130)
    except Exception:
        parser.exit(1, 'Unable to run the author MCP.\n')
