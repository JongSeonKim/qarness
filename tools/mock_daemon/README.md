# qarness mock daemon

qarness PC 제어 계약의 상대편을 맡는 독립 개발 도구입니다.

## 켜 두고 쓰기

```sh
qarness-mock-daemon start --server URL [--profile NAME]   # 처음 한 번. 브라우저에서 승인
qarness-mock-daemon start [--profile NAME]                # 다음부터
qarness-mock-daemon status [--profile NAME]
qarness-mock-daemon stop [--profile NAME]
```

- `start`는 등록이 없거나 저장한 주소와 다른 서버를 주면 브라우저 `connect`를 하고, `run`을
  백그라운드로 띄운 뒤 첫 연결 결과를 알리고 끝납니다. 터미널을 닫아도 계속 돕니다. 이미 돌고
  있으면 새로 띄우지 않습니다. 로그인할 때 자동으로 시작하지는 않습니다.
- 서버가 저장한 자격을 `auth_expired`로 거절하면 브라우저 승인 화면을 한 번 엽니다. 자격의 기한이
  남았으면 등록이 없어진 것으로 보고 새로 등록하고(서버 데이터를 비운 경우), 지났거나 5초 안에
  지나면 재인증합니다. 승인하지 않거나 기한이 지나면 멈추고, `status`에 까닭과 할 일을 남깁니다.
- 웹에서 연결을 해제했거나 다른 PC로 바꿨으면(`stale_epoch`) 브라우저를 열지 않고 멈춥니다.
- 로그는 프로필 폴더의 `daemon.log`(`0600`, 256KB씩 두 개까지)이고 자격과 승인 주소는 적지
  않습니다. 도구 코드를 갱신했으면 `stop` 후 `start`를 다시 실행합니다.

## 직접 다루기

```sh
qarness-mock-daemon connect --server URL [--profile NAME] [--device-code] [--new | --replace | --resume]
qarness-mock-daemon run [--profile NAME] [--transport wss|https]
qarness-mock-daemon scene [NAME] [--profile NAME]
qarness-mock-daemon reset [--profile NAME]
qarness-mock-daemon --version
```

`scene`은 백그라운드 대몬에도 적용됩니다. `connect`, `run`, `reset`은 백그라운드 대몬이 돌고 있는
프로필에서는 거절되므로 먼저 `stop`합니다.

- `connect`는 로컬 시작 페이지를 열어 컨트롤러의 승인을 기다리고, 콜백을 받으면
  `303`으로 S12에 돌려보낸 뒤 토큰을 교환해 등록을 저장합니다. 취소 콜백은 토큰을
  교환하지 않고 끝납니다.
- `connect`는 옵션이 없으면 이 서버의 등록이나 마치지 못한 요청이 저장돼 있을 때 재인증
  (`resume`), 없을 때 등록(`register`)을 보냅니다. 저장한 등록으로 재인증할 때는 그 자격을
  `prepare`의 `Authorization` 헤더에 싣고, 서버가 같은 PC임을 확인하면 S12가 「연결」을 묻지
  않습니다.
- `--new`는 저장한 등록이 있어도 등록(`register`)을 보냅니다. 서버에 이 PC의 등록이 없어
  재인증이 끝나면 `--new`로 다시 연결합니다.
- `--replace`는 지금 등록된 PC를 이 프로필로 바꾸겠다고 요청합니다. 교체는 승인 뒤 토큰
  교환이 성공할 때 일어납니다. 프로필마다 다른 PC로 보이므로 한 Mac에서 두 프로필로
  교체를 시험합니다.
- `run`이 `stale_epoch`를 받거나 재인증이 `revoked`를 받으면 저장한 자격을 지웁니다.
  교체·해제된 PC의 `run`은 다음 요청(늦어도 다음 신호)에서 `stale_epoch`를 받습니다.
- `--device-code`는 `/v1/auth/device`에서 받은 검증 주소와 사용자 코드를 터미널에
  보이고, 기기 코드 원문으로 토큰을 폴링합니다. 폴링 간격은 응답의 `interval`에서
  시작해 `slow_down`마다 5초 늘립니다. 재인증은 저장한 등록을
  `known_registration`으로 보내고, 새 연결의 토큰 응답을 잃은 뒤에는 저장한
  요청 ID를 `previous_request_id`로 보냅니다.
- `token-lost` 장면은 토큰 응답을 받은 것처럼 요청을 보내되 응답을 버립니다. 새
  연결이면 등록 정보를 지우고 요청 ID를 남기며, 재인증이면 저장한 값을 그대로
  둡니다. 장면을 되돌리고 `connect`를 다시 실행하면 같은 등록을 다시 인증합니다.
- `run`은 저장한 자격으로 `session.hello`를 보내고 첫 `session.heartbeat` 신호, 대조·배정
  요청의 순서로 이어 보냅니다. 자격은 요청 헤더로만 보내며,
  `accepted: false` 응답에도 연결을 유지합니다. 끊기면 물러섰다 다시 연결하고
  영구 오류에서는 멈춥니다.
- 대조(`tasks.reconcile`)는 WebSocket에서 30초마다, HTTPS에서 5초마다 보내고, 배정 요청(`tasks.claim`)은
  연결 직후와 대조 뒤, 작업이 끝날 때마다 다시 보냅니다. 가진 작업이 2개보다 적으면 `limit=1`, 아니면
  `limit=0`입니다.
  받은 배정은 상태 파일에 저장하고, 자리가 있으면 곧바로 시작 허가(`tasks.start`)를 요청합니다. 자리는
  PC에 2개, 제공자마다 1개이며, 자리가 없는 작업은 `pc_full`·`provider_full` 대기를
  `tasks.progress`로 알리고 자리가 나면 시작합니다.
- 대조에는 종료 확인(`termination_updates`)을 함께 실을 수 있지만 배정 요청에는 `limit`·`held_task_ids`·`held`만
  싣습니다.
- 시작 허가에 응답을 받지 못한 요청은 대조에서 서버가 본 적 없으면 같은 요청 ID로 다시 보내고,
  허가했으면 기동하지 않고 `grant_lost`로 끝냅니다. 거절당하면 그 사유로 끝냅니다(`tasks.result`,
  `termination=not_started`).
- 허가받은 작업은 시작 시각을 담은 `running` 진행 보고를 보내고, 3초 뒤 장면이 정한 결과를
  `tasks.result`(`termination=confirmed`)로 보냅니다. 실제 CLI를 실행하지 않고, 명세에 적힌 자리마다
  `[모의]`로 시작하는 글 파일과 1280×800 PNG 파일을 만들어 결과에 적은 뒤 결과가 수락되면 조각으로
  나누어 보냅니다. 끝 보고는 서버가 답할 때까지 저장해 두고 다시 보냅니다.
- WebSocket에서는 `session.hello`에 `wake`를 함께 협상합니다. `tasks.wake`를 받으면 `received:true`로
  답하고 다음 30초 주기를 기다리지 않고 `tasks.claim`을 보냅니다. 자리가 없으면 `limit=0`이고, claim을
  보내는 중에 받은 알림은 그 응답 뒤의 claim 한 번으로 합칩니다.
- 열린 WebSocket으로 `tasks.cancel`을 받으면 `received:true`로 답하고, 대조의 `cancel_requested`도
  같은 취소로 처리합니다. 허가 전 작업은 `canceled/not_started`로, 실행 중 작업은 `stopping`을
  보고한 뒤 2초 뒤에 결과를 보냅니다. 이미 끝난 작업은 `already_terminal`로 답하며 같은 취소를
  두 번 처리하지 않습니다.
- `resolved=true`를 받은 작업은 보유 목록에서 빠지지만 자리는 유지되고, 60초 뒤
  `termination_updates`를 보낸 뒤 자리를 비웁니다. 끝 보고에서 이미 종료를 확인한 작업은 자리를
  다시 차지하지 않고, 다음 대조에 종료 확인을 싣습니다. 보유 작업과 보내지 못한 결과, 종료 확인은
  다시 시작해도 남아 있습니다.
- 실행 중에 연결을 해제하면 점유와 Run이 그대로 남고, PC를 교체(`--replace`)하면 서버가 그 Run을
  끝내고 점유를 풉니다. 저장한 작업은 새 등록에서 쓰지 않습니다.
- 상태는 `~/.qarness-mock-daemon/{profile}/state.json`, 장면은 같은 폴더의 `scene`
  파일에 둡니다. 폴더는 `0700`, 파일은 `0600`이며 임시 파일에 쓴 뒤 바꿉니다.
- 장면은 실행 중인 `run`이 다음 신호부터 적용합니다. 이름 없이 `scene`을 실행하면 목록과
  현재 장면을 보입니다.

  | 장면 | 대몬이 하는 일 |
  | --- | --- |
  | `normal` | 두 CLI와 두 역할이 준비된 상태를 보고합니다. |
  | `token-lost` | `connect`에서 토큰 응답을 버립니다. |
  | `not-ready` | 실행 격리가 준비되지 않았다고 보고합니다. |
  | `old-protocol` | 지원하지 않는 프로토콜 버전으로 협상합니다. |
  | `review-unsupported` | 두 CLI의 검토 역할만 지원하지 않는다고 보고합니다. |
  | `login-expired` | Claude 로그인이 만료됐다고 보고합니다. |
  | `model-gone` | 모의 모델이 빠진 목록을 보고합니다. |
  | `late` | 60초 지난 표본을 신호로 보냅니다. |
  | `silent` | 종료 프레임 없이 끊고 100초 뒤 돌아옵니다. 장면이 그대로여도 다시 끊지 않습니다. |
  | `claim-lost` | 배정 응답을 버리고 `limit=0`으로 같은 배정을 되찾습니다. |
  | `grant-lost` | 허가 응답을 버리고 연결을 끊은 뒤, 대조에서 허가를 확인하면 `grant_lost`로 끝냅니다. |
  | `fail` | 두 번째 단계(단계가 하나면 그 단계)를 `failed`로, 판정을 `FAIL`로 보고합니다. |
  | `blocked` | 두 번째 단계를 `blocked`, 뒤 단계를 `not_run`, 판정을 `BLOCKED`로 보고합니다. |
  | `cli-error` | 실행을 `failed`(`cli_error`)로 끝내고 판정을 보내지 않습니다. |
  | `model-unconfirmed` | 실제 모델을 확인하지 못한 `PASS` 결과를 보고합니다. |
  | `model-mismatch` | 요청과 다른 모델(`mock-other`)을 관측했다고 보고합니다. |
  | `file-missing` | 결과에 적은 파일 하나를 만들지 못했다고 `artifacts.fail`로 알립니다. |
  | `file-secret` | 첫 글 파일에 비밀값처럼 보이는 가짜 값을 넣어 그 파일이 격리되게 합니다. |
  | `upload-cut` | 첫 파일의 둘째 조각에서 끊고 새 `upload_id`로 처음부터 다시 보냅니다. |
  | `resend` | 끝 보고의 첫 응답을 버리고 같은 보고를 다시 보냅니다. |
  | `slow` | 작업을 3분 동안 실행합니다. 중단하면 첫 단계 결과와 파일만 담은 `canceled/confirmed`를 보고합니다. |
  | `stop-unconfirmed` | 작업을 3분 동안 실행합니다. 중단하면 `canceled/unconfirmed`를 보고하고 60초 뒤 `termination_updates`를 보냅니다. |
  | `crash` | 작업을 시작하고 10초 뒤 새 세션을 열어 `outcome_unknown/unconfirmed`를 보고합니다. 정리되기 전에는 종료를 확인하지 않습니다. |
  | `review-mismatch` | 검토에서 첫 단계를 `mismatched`, 결과를 `verdict_mismatch`로, 원인을 `tc_defect`로 보고합니다. |
  | `review-unread` | 검토에서 `confirmed`를 보고하되 증거의 열람을 모두 `unconfirmed`로 적습니다. |

- 검토 작업(`role=review`)은 `evidence_refs`의 증거를 `artifacts.read`로 끝까지 받아 크기를 `size_bytes`와
  맞춰 본 뒤 `mock-review`의 검토 결과를 보냅니다. `normal`은 모든 단계가 `matched`인 `confirmed`이고,
  등록된 증거가 없거나 `unavailable_evidence`나 `evidence_issues`가 있으면 `insufficient_evidence`입니다.
  `artifacts.read`가 `unavailable`로 답하면 같은 조각을 아래와 같은 간격으로 다시 요청합니다. 받은 크기가
  `size_bytes`와 다르거나 `evidence_unavailable`처럼 다시 시도할 수 없는 오류를 받으면 그 검토를
  `failed`(`evidence_unavailable`)로 끝냅니다. `stale_dispatch`면 결과를 보내지 않고 작업을 버립니다.
- `artifacts.finish`가 `unavailable`로 답하면 같은 요청을 1·2·4·8·16·30초 간격으로 다시
  보내고, `failed`로 답한 파일은 다시 보내지 않습니다.

  `normal`은 모든 단계가 `passed`인 `PASS` 결과를 보고합니다. 결과 장면은 작업을 끝낼 때의
  장면을 따릅니다.

- Ctrl-C와 `SIGTERM`은 제어 연결을 정상 종료(WebSocket 1000)한 뒤 끝냅니다.
- `--version`은 `mock`을 출력합니다. 프로필 기본값은 `default`이고 PC 이름은 항상
  `모의 · {profile}`입니다.
- 자격 증명과 콜백 코드·state는 표준 출력·오류·주소에 쓰지 않습니다.
- 사용자 코드와 검증 주소는 표준 출력에 쓰지만 기기 코드 원문은 출력하지 않습니다.

자체 시험은 표준 라이브러리 `unittest`로 실행합니다.

```sh
uv run --project tools/mock_daemon --locked python -m unittest discover -s tools/mock_daemon/tests -v
```
