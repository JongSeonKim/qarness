# qarness author MCP

qarness 작성 API에 연결하는 독립 stdio 패키지입니다. 작성 지침, 프로젝트·TC·Tool·TC 분류 조회와 변경 제안 제출을 지원합니다. 제안 반영은 웹 콘솔에서 사람이 결정합니다.

## 빌드와 설치

저장소 루트에서 아래 명령으로 빌드합니다. 빌드에는 uv와 Python 3.14가 필요합니다. 다른 Python 3.12 이상을 사용하려면 `QARNESS_BUILD_PYTHON`에 해당 버전이나 실행 경로를 지정합니다.

```sh
tools/author_mcp/build_verified.sh
```

빌드는 임시 가상환경에 `build-requirements.lock`의 버전과 해시대로 빌드 의존성을 설치합니다. 결과는 `tools/author_mcp/dist/`에 생깁니다.

- `qarness_author_mcp-0.1.0-py3-none-any.whl`
- `requirements.lock`
- `SHA256SUMS`의 wheel과 잠금 파일 SHA-256

신뢰한 빌드 결과에서 두 SHA-256을 가져와 새 가상환경에 설치합니다. 아래의 해시는 해당 값으로 바꿉니다.

```sh
uv venv --python 3.14 ./author-env
python3 tools/author_mcp/install_verified.py \
  --python ./author-env/bin/python \
  --wheel tools/author_mcp/dist/qarness_author_mcp-0.1.0-py3-none-any.whl \
  --wheel-sha256 'WHEEL_SHA256' \
  --lock tools/author_mcp/dist/requirements.lock \
  --lock-sha256 'LOCK_SHA256'
```

검증기는 두 파일의 존재 여부와 해시를 먼저 검사합니다. 일치하면 잠금 파일의 버전·해시로 의존성을 설치하고, 추가 의존성 해석 없이 wheel을 설치합니다. Windows의 가상환경 Python 경로는 `author-env\Scripts\python.exe`입니다.

## 작성 키 등록과 MCP 연결

콘솔의 계정 설정에서 작성 키를 발급받고, HTTPS origin을 지정해 대화형 터미널에서 등록합니다. 같은 origin으로 키를 다시 등록하면 해당 자격 증명이 교체됩니다.

```sh
./author-env/bin/qarness-author-mcp configure --origin https://qarness.example.org
```

등록 프롬프트는 입력을 표시하지 않습니다. 키는 macOS Keychain, Windows Credential Manager, 또는 Linux 데스크톱의 Secret Service에 origin별로 보관합니다. Linux에서는 로그인 세션의 Secret Service가 열려 있어야 합니다.

MCP 호스트에는 설치한 실행 파일의 절대 경로와 다음 인자만 지정합니다.

```json
{
  "command": "/absolute/path/author-env/bin/qarness-author-mcp",
  "args": ["serve", "--origin", "https://qarness.example.org"]
}
```

origin에는 호스트와 필요한 경우 포트만 넣습니다. stdio 프로세스가 시작할 때 origin을 고정하고, HTTPS 인증서를 검증하며 리디렉션을 거절합니다. HTTP 호출마다 해당 origin의 키를 읽어 Bearer 헤더로만 전송합니다.

`proposal_submit`을 처음 호출할 때 제안 한 건에 쓸 UUIDv4를 소문자 하이픈 표기로 생성해 `idempotency_key`에 넣습니다. 요청이 시간 초과되거나 MCP가 재시작된 뒤에도 같은 제안은 같은 키와 본문으로 다시 호출합니다. 새 제안에는 새 키를 사용합니다. 500 응답 뒤에는 원인이 해결되면 같은 키로 접수 결과를 확인합니다. 키를 잃어버렸다면 콘솔에서 접수 여부를 확인합니다.

## 로컬 검증

저장소 루트에서 테스트 PostgreSQL·S3 스택을 켠 뒤 실행합니다.

```sh
QARNESS_WEB_TEST_POSTGRES=1 uv run pytest -n0 \
  -p tests.conftest -p tests.integration.conftest \
  tools/author_mcp/tests/test_installed_wheel.py
```

시험은 새 가상환경 설치, 로컬 HTTPS 컨트롤러와의 stdio 호출, 실제 PostgreSQL 권한·철회 검사, 임시 메모리 자격 증명 저장소에 대한 비표시 입력, wheel·잠금 파일의 누락과 변조를 검증합니다.
