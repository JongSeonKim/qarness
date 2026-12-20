from subprocess import CompletedProcess

from deploy import preview_target as preview


class FakeSecurity:
    """Model the macOS security commands in memory using synthetic credentials."""

    def __init__(self, installer_password: str) -> None:
        self.items = {
            preview.INSTALLER_PASSWORD: installer_password,
            preview.ADMIN_EMAIL: 'fixture-preview@example.com',
            preview.ADMIN_PASSWORD: 'Fixture preview 123!',
            preview.S3_KEY_ID: 'fixture-key-id',
            preview.S3_SECRET: 'fixture-secret-key',
        }
        self.writes = 0
        self.read_error = False
        self.ignore_write = False

    def __call__(
        self, args: list[str], *, input: bytes, capture_output: bool, check: bool, timeout: int
    ) -> CompletedProcess[bytes]:
        assert args[0] == '/usr/bin/security'
        assert capture_output and not check and timeout > 0
        assert all(value not in argument for value in self.items.values() for argument in args)
        if args == ['/usr/bin/security', '-i']:
            prefix = f'add-generic-password -U -a qarness-preview -s {preview.APP_PASSWORD} -w '
            line = input.decode()
            assert line.startswith(prefix) and line.endswith('\n') and line.count('\n') == 1
            value = line.removeprefix(prefix).removesuffix('\n')
            assert all(value not in argument for argument in args)
            if not self.ignore_write:
                self.items[preview.APP_PASSWORD] = value
                self.writes += 1
            return CompletedProcess(args, 0, input, b'')
        assert args == ['/usr/bin/security', 'find-generic-password', '-a', 'qarness-preview', '-s', args[5], '-w']
        assert not input
        if self.read_error:
            return CompletedProcess(args, 1, b'', self.items[preview.INSTALLER_PASSWORD].encode())
        value = self.items.get(args[5])
        if value is None:
            return CompletedProcess(args, 44, b'', b'item missing')
        return CompletedProcess(args, 0, f'{value}\n'.encode(), b'')
