from types import SimpleNamespace

import pytest

from fastapi import Request

from backend.common.http import client_ip

pytestmark = pytest.mark.unit

_HEADER = 'Fly-Client-IP'
_PEER = '172.16.0.10'


def _visitor(*sent: str, header: str = _HEADER, peer: str = _PEER) -> str:
    return client_ip(
        Request({
            'type': 'http',
            'app': SimpleNamespace(state=SimpleNamespace(client_ip_header=header)),
            'client': (peer, 50000),
            'headers': [(_HEADER.lower().encode(), value.encode()) for value in sent],
        })
    )


@pytest.mark.parametrize(
    'sent',
    [
        (),
        ('',),
        ('unknown',),
        ('203.0.113.7:443',),
        ('2001:db8::1%eth0',),
        ('203.0.113.7, 203.0.113.8',),
        ('203.0.113.7', '203.0.113.7'),
    ],
)
def test_unusable_header_falls_back_to_the_peer(sent: tuple[str, ...]) -> None:
    """Count a request under its connection when the header does not name exactly one address."""
    assert _visitor(*sent) == _PEER


@pytest.mark.parametrize(
    ('first', 'second', 'same'),
    [
        ('2001:db8::1', '2001:0DB8:0:0:0:0:0:1', True),
        ('2001:db8::1', '2001:db8::ffff:0:0:2', True),
        ('2001:db8::1', '2001:db8:0:1::1', False),
        ('203.0.113.7', '::ffff:203.0.113.7', True),
        ('203.0.113.7', '\t 203.0.113.7 \t', True),
        ('::ffff:203.0.113.7', '::ffff:203.0.113.8', False),
    ],
)
def test_one_visitor_has_one_identity(first: str, second: str, *, same: bool) -> None:
    """Match spellings of one address and addresses in one IPv6 /64, from the header or the connection."""
    assert (_visitor(first) == _visitor(second)) is same
    assert (_visitor(header='', peer=first) == _visitor(header='', peer=second)) is same
