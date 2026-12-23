import unittest

from unittest.mock import patch

import httpx

from qarness_mock_daemon import callback as callback_module
from qarness_mock_daemon.callback import CallbackListener, CallbackOutcome
from qarness_mock_daemon.constants import CALLBACK_HEADERS, CALLBACK_REFUSED_TEXT

_ORIGIN = 'https://qarness.example'
_REQUEST_ID = 'P1'
_STATE = 'expected-state'
_CODE = 'example-code'
_LOCATION = f'{_ORIGIN}/daemon/connect?request={_REQUEST_ID}'


class CallbackListenerTest(unittest.TestCase):
    listener: CallbackListener
    client: httpx.Client

    def setUp(self) -> None:
        self.listener = CallbackListener(
            controller_origin=_ORIGIN,
            request_id=_REQUEST_ID,
            expected_state=_STATE,
        ).start()
        self.client = httpx.Client(
            trust_env=False,
            follow_redirects=False,
            timeout=2.0,
        )

    def tearDown(self) -> None:
        self.client.close()
        self.listener.close()

    @property
    def callback_url(self) -> str:
        return f'http://127.0.0.1:{self.listener.port}/callback'

    def assert_refused(self, response: httpx.Response) -> None:
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.text, CALLBACK_REFUSED_TEXT)
        self.assertEqual(response.headers['content-type'], 'text/plain; charset=utf-8')
        for name, value in CALLBACK_HEADERS.items():
            self.assertEqual(response.headers[name], value)
        self.assertNotIn('location', response.headers)
        for secret in (_STATE, _CODE):
            self.assertNotIn(secret, response.text)
            self.assertNotIn(secret, str(response.headers))

    def test_invalid_callbacks_are_refused_and_keep_the_listener_open(self) -> None:
        other_path = self.client.post(
            f'http://127.0.0.1:{self.listener.port}/other',
            data={'code': _CODE, 'state': _STATE},
        )
        self.assertEqual(other_path.status_code, 404)
        self.assertNotIn('location', other_path.headers)

        wrong_method = self.client.get(self.callback_url)
        self.assert_refused(wrong_method)

        wrong_host = self.client.post(
            self.callback_url,
            headers={'Host': f'127.0.0.1:{self.listener.port + 1}'},
            data={'code': _CODE, 'state': _STATE},
        )
        self.assert_refused(wrong_host)

        wrong_origin = self.client.post(
            self.callback_url,
            headers={'Origin': 'https://evil.example'},
            data={'code': _CODE, 'state': _STATE},
        )
        self.assert_refused(wrong_origin)

        wrong_media = self.client.post(
            self.callback_url,
            content=f'code={_CODE}&state={_STATE}'.encode(),
            headers={'Content-Type': 'application/json'},
        )
        self.assert_refused(wrong_media)

        duplicate = self.client.post(
            self.callback_url,
            content=f'code={_CODE}&code=other&state={_STATE}'.encode(),
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assert_refused(duplicate)

        extra = self.client.post(
            self.callback_url,
            data={'code': _CODE, 'state': _STATE, 'extra': 'value'},
        )
        self.assert_refused(extra)

        missing = self.client.post(self.callback_url, data={'state': _STATE})
        self.assert_refused(missing)

        bad_error = self.client.post(
            self.callback_url,
            data={'error': 'denied', 'state': _STATE},
        )
        self.assert_refused(bad_error)

        wrong_state = self.client.post(
            self.callback_url,
            data={'code': _CODE, 'state': 'forged'},
        )
        self.assert_refused(wrong_state)

        oversized = self.client.post(
            self.callback_url,
            content=f'code={"x" * 8200}&state={_STATE}'.encode(),
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
        )
        self.assert_refused(oversized)

        valid = self.client.post(
            self.callback_url,
            headers={'Origin': 'null'},
            data={'code': _CODE, 'state': _STATE},
        )
        self.assertEqual(valid.status_code, 303)
        self.assertEqual(valid.headers['location'], _LOCATION)
        self.assertEqual(valid.content, b'')
        for name, value in CALLBACK_HEADERS.items():
            self.assertEqual(valid.headers[name], value)
        self.assertEqual(self.listener.wait(1.0), CallbackOutcome(code=_CODE))

    def test_repeated_valid_callback_returns_the_same_303_and_keeps_the_first_code(self) -> None:
        first = self.client.post(
            self.callback_url,
            data={'code': _CODE, 'state': _STATE},
        )
        self.assertEqual(first.status_code, 303)
        self.assertEqual(self.listener.wait(1.0), CallbackOutcome(code=_CODE))
        repeated = self.client.post(
            self.callback_url,
            headers={'Origin': _ORIGIN},
            data={'code': 'second-code', 'state': _STATE},
        )
        self.assertEqual(repeated.status_code, 303)
        self.assertEqual(repeated.headers['location'], _LOCATION)
        self.assertEqual(self.listener.wait(0.1), CallbackOutcome(code=_CODE))

    def test_allowed_origins_and_cancel_callback(self) -> None:
        for origin in (None, 'null', _ORIGIN):
            with self.subTest(origin=origin):
                listener = CallbackListener(
                    controller_origin=_ORIGIN,
                    request_id=_REQUEST_ID,
                    expected_state=_STATE,
                ).start()
                try:
                    headers: dict[str, str] = {}
                    if origin is not None:
                        headers['Origin'] = origin
                    response = self.client.post(
                        f'http://127.0.0.1:{listener.port}/callback',
                        headers=headers,
                        data={'error': 'access_denied', 'state': _STATE},
                    )
                    self.assertEqual(response.status_code, 303)
                    self.assertEqual(response.headers['location'], _LOCATION)
                    self.assertEqual(
                        listener.wait(1.0),
                        CallbackOutcome(error='access_denied'),
                    )
                finally:
                    listener.close()

    def test_listener_wait_times_out_until_a_callback_arrives(self) -> None:
        self.assertIsNone(self.listener.wait(0.05))
        response = self.client.post(
            self.callback_url,
            content=f'code={_CODE}&state={_STATE}'.encode(),
            headers={'Content-Type': 'application/x-www-form-urlencoded; charset=utf-8'},
        )
        self.assertEqual(response.status_code, 303)
        self.assertEqual(self.listener.wait(1.0), CallbackOutcome(code=_CODE))

    def test_non_ascii_state_is_refused_and_a_later_callback_is_accepted(self) -> None:
        refused = self.client.post(
            self.callback_url,
            data={'code': _CODE, 'state': '상태'},
        )
        self.assert_refused(refused)
        self.assertIsNone(self.listener.wait(0.05))
        valid = self.client.post(
            self.callback_url,
            data={'code': _CODE, 'state': _STATE},
        )
        self.assertEqual(valid.status_code, 303)
        self.assertEqual(self.listener.wait(1.0), CallbackOutcome(code=_CODE))

    def test_success_response_disconnect_still_accepts_the_code(self) -> None:
        original_send = callback_module._CallbackHandler._send

        def disconnect(_handler: object, status: int, body: bytes, *, location: str | None = None) -> None:
            if status == 303:
                raise BrokenPipeError
            original_send(_handler, status, body, location=location)

        with patch('qarness_mock_daemon.callback._CallbackHandler._send', disconnect):
            try:
                self.client.post(
                    self.callback_url,
                    data={'code': _CODE, 'state': _STATE},
                )
            except httpx.HTTPError:
                pass
        self.assertEqual(self.listener.wait(1.0), CallbackOutcome(code=_CODE))


if __name__ == '__main__':
    unittest.main()
