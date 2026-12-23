# qarness mock daemon

qarness PC 제어 계약의 상대편을 맡는 독립 개발 도구입니다. 브라우저 로그인
`connect`, 제어 연결 `run`, 장면 선택, 상태 저장과 초기화를 제공합니다.

```sh
qarness-mock-daemon connect --server URL [--profile NAME]
qarness-mock-daemon run [--profile NAME] [--transport wss|https]
qarness-mock-daemon scene [normal|not-ready|old-protocol] [--profile NAME]
qarness-mock-daemon reset [--profile NAME]
qarness-mock-daemon --version
```

- `connect`는 로컬 시작 페이지를 열어 컨트롤러의 승인을 기다리고, 콜백을 받으면
  `303`으로 S12에 돌려보낸 뒤 토큰을 교환해 등록을 저장합니다. 취소 콜백은 토큰을
  교환하지 않고 끝납니다.
- `run`은 저장한 자격으로 `session.hello`를 보내고 빈 대조·배정 요청과
  `session.heartbeat` 신호를 이어 보냅니다. 자격은 요청 헤더로만 보내며,
  `accepted: false` 응답에도 연결을 유지합니다. 끊기면 물러섰다 다시 연결하고
  영구 오류에서는 멈춥니다.
- 상태는 `~/.qarness-mock-daemon/{profile}/state.json`, 장면은 같은 폴더의 `scene`
  파일에 둡니다. 폴더는 `0700`, 파일은 `0600`이며 임시 파일에 쓴 뒤 바꿉니다.
- `old-protocol` 장면은 지원하지 않는 프로토콜 버전으로 협상합니다.
- `--version`은 `mock`을 출력합니다. 프로필 기본값은 `default`이고 PC 이름은 항상
  `모의 · {profile}`입니다.
- 자격 증명과 로그인 코드는 표준 출력·오류·주소에 쓰지 않습니다.

자체 시험은 표준 라이브러리 `unittest`로 실행합니다.

```sh
uv run --project tools/mock_daemon --locked python -m unittest discover -s tools/mock_daemon/tests -v
```
