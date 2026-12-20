import json
import sys

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

# Separate process so the command exercises the same stdin, argv and exit
# boundaries as flyctl. Persist public events only, including secret names.
SCRIPT = """
import json
import sys
import tomllib
from pathlib import Path

state_path = Path(__file__).with_suffix('.json')
state = json.loads(state_path.read_text())
args = sys.argv[1:]
data = sys.stdin.buffer.read()
for credential in state['forbidden']:
    assert all(credential not in arg for arg in args)
if args[:2] == ['apps', 'list']:
    print(json.dumps([{'Name': state['app']}]))
    sys.exit(0)
assert args[args.index('--app') + 1] == state['expected_app']
if args[:2] == ['machine', 'list']:
    print(json.dumps(state['machines']))
    sys.exit(0)
state['events'].append(args)
if args[:2] == ['machine', 'stop']:
    assert [machine['id'] for machine in state['machines']] == [args[2]]
    if not state.get('leave_running'):
        state['machines'][0]['state'] = 'stopped'
    if state.get('change_on_stop'):
        state['machines'][0]['config']['env']['INSTANCE_ID'] = 'other-instance'
elif args[:2] == ['machine', 'start']:
    assert '--wait' in args and [machine['id'] for machine in state['machines']] == [args[2]]
    assert state['machines'][0]['state'] == 'stopped'
    state['machines'][0]['state'] = 'started'
elif args[:2] == ['secrets', 'import']:
    assert '--stage' in args
    values = dict(line.split('=', 1) for line in data.decode().splitlines())
    assert values.keys() == {'DATABASE_PASSWORD', 'JWT_SIGNING_KEY', 'S3_ACCESS_KEY_ID', 'S3_SECRET_ACCESS_KEY'}
    assert all(values[key] == repr(value) for key, value in state['expected_secrets'].items())
    assert len(values['JWT_SIGNING_KEY']) == 66
    # Simulate a subprocess that prints sensitive diagnostics. The caller must discard them.
    print(data.decode(), file=sys.stderr)
elif args[0] == 'deploy':
    config = Path(args[args.index('--config') + 1])
    assert config == Path('deploy/preview.toml')
    settings = tomllib.loads(config.read_text())
    assert settings['app'] == state['expected_app']
    if '--build-only' in args:
        assert '--remote-only' in args and '--push' in args
        assert (config.parent / settings['build']['dockerfile']).is_file()
        build_sha = args[args.index('--build-arg') + 1].removeprefix('BUILD_COMMIT=')
        assert len(build_sha) == 40
        state['built'] = {
            'sha': build_sha,
            'tracked': Path('build-proof.txt').read_text(),
            'untracked': Path('worktree-only.txt').exists(),
        }
        tag = f"registry.fly.io/{state['app']}:deployment-fake"
        print(f"#29 pushing manifest for {tag}-other@sha256:{'3' * 64}", file=sys.stderr)
        if not (state.get('missing_digest') or state.get('summary_digest_only')):
            line = f"#30 pushing manifest for {tag}@{state['digest']}"
            print(line, file=sys.stderr)
            print(line + ' 4.3s done', file=sys.stderr)
        if state.get('conflicting_digest'):
            print(f"#30 pushing manifest for {tag}@sha256:{'4' * 64}", file=sys.stderr)
        summary = f"{tag}@{state['digest']}" if state.get('summary_digest_only') else tag
        print(f"image: {summary}", file=sys.stderr)
        print("image size: 77 MB", file=sys.stderr)
    else:
        assert '--ha=false' in args
        assert args[args.index('--image') + 1] == f"registry.fly.io/{state['app']}@{state['digest']}"
        previous = state['machines'][0]['state'] if state['machines'] else 'started'
        digest = 'sha256:' + '4' * 64 if state.get('wrong_machine_digest') else state['digest']
        state['machines'] = [{
            'id': 'abcdef', 'state': previous, 'region': 'nrt', 'image_ref': {'digest': digest},
            'config': {'env': state['env'], 'services': [{'autostart': False}]},
        }] if not state.get('fail_deploy') else state['machines']
else:
    raise AssertionError(args)
state_path.write_text(json.dumps(state))
if '--image' in args and state.get('fail_deploy'):
    print(' '.join(state['forbidden']), file=sys.stderr)
    sys.exit(1)
"""


class FakeFly:
    def __init__(self, directory: Path, app: str, env: dict[str, str]) -> None:
        self.executable = directory / 'fixture-flyctl'
        self.executable.write_text(f'#!{sys.executable}\n' + SCRIPT)
        self.executable.chmod(0o700)
        self.state_file = self.executable.with_suffix('.json')
        self.update(
            app=app,
            expected_app=app,
            env=env,
            digest='sha256:' + '2' * 64,
            forbidden=[],
            expected_secrets={},
            events=[],
            machines=[],
        )

    def state(self) -> dict:
        return json.loads(self.state_file.read_text())

    def update(self, **changes: object) -> None:
        state = self.state() if self.state_file.exists() else {}
        state.update(changes)
        self.state_file.write_text(json.dumps(state))
