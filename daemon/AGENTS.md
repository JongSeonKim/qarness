# qarness-runner 개발 지침

이 저장소는 macOS 대몬, Docker 워커 실행 관리자, 서명된 설치 패키지를 관리합니다.

- `daemon/`은 서버 연결, 로그인, 설정, 저널, 작업 할당을 담당합니다.
- `runner/`는 실행 관리자와 컨테이너·프로바이더 어댑터를 담습니다.
- `workers/tc/`와 `workers/review/`는 역할별 워커 이미지를 담습니다.
- `deploy/`는 릴리스 매니페스트, 설치 패키지 빌드, 서명 도구를 담습니다.
- `tools/`는 저장소 경계 검사 등 개발 전용 도구를 담습니다.
- `tests/`는 테스트를 담습니다.

## 개발 명령

```sh
uv sync
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run pyright
uv run python tools/boundary.py .
```

## 저장소 경계와 배포

- `qarness-web`과 기존 `qarness` 소스는 가져오기, 체크아웃, 상대 경로 참조를 금지합니다.
- 대몬 프로토콜 계약은 R2에서 추가하는 `contracts.lock`의 다이제스트로만 가져옵니다.
- 비밀값, 키, 자격 증명을 저장소, CI, 설치 패키지에 넣지 않습니다.
- 프로덕션 승인을 받기 전에는 테스트 채널로만 배포합니다.
- 외부 GitHub Actions는 전체 커밋 SHA로 고정합니다.
