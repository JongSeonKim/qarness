import struct
import unittest
import zlib

from qarness_mock_daemon.execute import execute, restarted, stopped

_JOB_SPEC = {
    'requested_model': 'mock-exec',
    'input': {
        'steps': [
            {'step_id': 'ST1', 'artifact_ids': ['s1-1', 's1-2', 's1-t']},
            {'step_id': 'ST2', 'artifact_ids': ['s2-1', 's2-2', 's2-t']},
        ],
    },
    'artifacts': [
        {'artifact_id': 's1-1', 'path': 'out/s1-1.png'},
        {'artifact_id': 's1-2', 'path': 'out/s1-2.png'},
        {'artifact_id': 's1-t', 'path': 'out/s1-t.txt'},
        {'artifact_id': 's2-1', 'path': 'out/s2-1.png'},
        {'artifact_id': 's2-2', 'path': 'out/s2-2.png'},
        {'artifact_id': 's2-t', 'path': 'out/s2-t.txt'},
    ],
}


def _files(scene: str) -> dict[str, bytes]:
    outcome = execute(_JOB_SPEC, scene)
    return {item.artifact_id: item.data for item in outcome.files}


class ExecuteTest(unittest.TestCase):
    """Exercise the mock's generated evidence files."""

    def test_png_has_its_declared_header_and_inflated_length(self) -> None:
        """Encode a 1280 by 800 RGB PNG whose inflated scanlines cover every pixel."""
        data = _files('normal')['s1-1']

        self.assertTrue(data.startswith(bytes.fromhex('89504e470d0a1a0a')))
        width, height = struct.unpack('>II', data[16:24])
        self.assertEqual((width, height), (1280, 800))
        position = 8
        compressed = bytearray()
        while position < len(data):
            size, kind = struct.unpack('>I4s', data[position : position + 8])
            payload = data[position + 8 : position + 8 + size]
            if kind == b'IDAT':
                compressed.extend(payload)
            position += 12 + size
        inflated = zlib.decompress(bytes(compressed))
        self.assertEqual(len(inflated), height * (1 + width * 3))
        self.assertLessEqual(len(data), 200 * 1024)

    def test_the_same_artifact_id_always_makes_the_same_bytes(self) -> None:
        """Derive the pattern only from the artifact id, so repeated runs match."""
        first = _files('normal')
        second = _files('normal')

        self.assertEqual(first, second)
        self.assertNotEqual(first['s1-1'], first['s2-1'])

    def test_file_secret_changes_only_the_first_text_file(self) -> None:
        """Keep the normal result while adding a secret-like line to one text file."""
        normal = execute(_JOB_SPEC, 'normal')
        secret = execute(_JOB_SPEC, 'file-secret')
        changed = [
            item.artifact_id
            for before, item in zip(normal.files, secret.files, strict=True)
            if before.data != item.data
        ]

        self.assertEqual(changed, ['s1-t'])
        self.assertEqual(normal.state, secret.state)
        self.assertEqual(normal.reason, secret.reason)
        self.assertEqual(normal.observed_model, secret.observed_model)
        self.assertEqual(normal.output, secret.output)

    def test_stopped_confirmed_reports_only_the_first_step_and_its_files(self) -> None:
        """Keep the first step's evidence and mark the rest not run when a stop is confirmed."""
        outcome = stopped(_JOB_SPEC, confirmed=True)
        steps = outcome.output['steps']

        self.assertEqual(
            (outcome.state, outcome.reason, outcome.model_source), ('canceled', 'cancel', 'provider_event')
        )
        self.assertEqual([step['status'] for step in steps], ['passed', 'not_run'])
        self.assertEqual([step['artifact_ids'] for step in steps], [['s1-1', 's1-2', 's1-t'], []])
        self.assertEqual([item.artifact_id for item in outcome.files], ['s1-1', 's1-2', 's1-t'])
        self.assertEqual(outcome.output['verdict'], 'INCONCLUSIVE')

    def test_stopped_unconfirmed_has_no_output_or_files(self) -> None:
        outcome = stopped(_JOB_SPEC, confirmed=False)

        self.assertEqual((outcome.state, outcome.reason, outcome.output, outcome.files), ('canceled', 'cancel', {}, ()))
        self.assertEqual(outcome.model_source, 'provider_event')
        self.assertEqual(restarted(_JOB_SPEC).state, 'outcome_unknown')


if __name__ == '__main__':
    unittest.main()
