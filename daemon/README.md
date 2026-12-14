# qarness-runner — qarness 로컬 macOS 대몬과 실행·검토 Agent 워커(Docker 격리), 대몬 설치 패키지

`qarness-runner`는 로컬 대몬, Docker 워커 실행 관리자, 배포 도구를 함께 버전 관리합니다.
현재 CLI에서는 `--help`와 `--version`을 사용할 수 있습니다.

```sh
uv sync
uv run qarness-runner --version
uv run pytest -q
uv run python tools/boundary.py .
```

개발 명령과 저장소 경계 규칙은 [AGENTS.md](AGENTS.md)를 참고하세요.
