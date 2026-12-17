"""Supply a memory-backed credential store to the installed CLI during the isolated test."""

import json
import os
import re
import socket
import sys

from qarness_author_mcp import settings


class MemoryStore:
    """Bridge to a test-owned store without putting credentials in the child's environment."""

    def _exchange(self, request: dict) -> str | None:
        with socket.create_connection(
            ('127.0.0.1', int(os.environ['QARNESS_TEST_VAULT_PORT'])), timeout=5
        ) as connection:
            with connection.makefile('rwb') as stream:
                stream.write(json.dumps(request).encode() + b'\n')
                stream.flush()
                return json.loads(stream.readline())

    def get_password(self, service: str, account: str) -> str | None:
        """Get a credential from the parent test process."""
        return self._exchange({'service': service, 'account': account})

    def set_password(self, service: str, account: str, password: str) -> None:
        """Store a credential in the parent test process's memory."""
        self._exchange({'service': service, 'account': account, 'password': password})


settings._vault = MemoryStore


_KEY = re.compile(rb'qwa_[A-HJ-NP-Za-km-z2-9_-]{44}')


def _warn_if_key(entries: tuple[bytes, ...]) -> None:
    if any(_KEY.search(value) for value in entries):
        os.write(2, b'Author key found in process environment.\n')


def _watch_exports(event: str, args: tuple[bytes, ...]) -> None:
    if event == 'os.putenv':
        _warn_if_key(args)


_warn_if_key(tuple(os.environb) + tuple(os.environb.values()))
sys.addaudithook(_watch_exports)
