# qarness-runner — qarness 로컬 macOS 대몬과 실행·검토 Agent 워커(Docker 격리), 대몬 설치 패키지

`qarness-runner`는 로컬 대몬, Docker 워커 실행 관리자, 배포 도구를 함께 버전 관리합니다.

아래 명령은 `JongSeonKim/qarness` 저장소 루트에서 실행합니다.

```sh
uv sync
uv run qarness-runner --version
uv run pytest -q
uv run lint-imports
```

`daemon start`는 E01 설치 명령의 `--anchors /trust/anchors.json`과 설치자가 확인한
채널·키 ID·SPKI SHA-256·명세 SHA-256을 사용합니다. 명세와 분리 서명은 읽기 전용
`/release`에서 읽습니다. 검증을 통과하면 `/state/journal/daemon.lock`을 잡고
`daemon.jsonl`에 시작과 종료를 기록합니다. 현재 골격은 `ready`를 출력하고 종료
신호를 기다립니다. 서버 연결은 1.1 범위입니다.

E01 실행 명령은 Docker 기본 호스트 이름을 사용합니다. `--hostname`과 `--uts`는 지정하지 않습니다. 대몬은 이 이름으로 자기
컨테이너를 조회해 전체 ID의 접두어, 최초 이미지 참조, 로컬 이미지 ID를 확인합니다.
`docker exec qarness-daemon qarness-runner daemon selftest`도 Docker에 기록된 시작
인자로 같은 명세를 검증한 후 격리된 TC·검토 워커의 실행과 종료를 검사합니다.

개발 명령과 저장소 경계 규칙은 [AGENTS.md](AGENTS.md)를 참고하세요.
