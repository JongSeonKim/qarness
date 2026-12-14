# 로컬 빈 스택

qarness-web을 이 컴퓨터에서 빈 상태로 띄운다. 옛 58010 스택(`qarness-controller`)과 아무것도 나눠 쓰지 않는다.

| 항목 | 값 |
| --- | --- |
| Compose 프로젝트 | `qarness-web-local` |
| 포트(루프백) | API 59010, PostgreSQL 59011, S3 59012 (`stack.env`에서 바꿀 수 있다) |
| 볼륨 | `qarness_web_pg`, `qarness_web_s3` (실제 이름은 프로젝트 이름이 앞에 붙는다) |
| DB 계정·이름 | `qarness_web` |
| 버킷 | `qarness-web-evidence`. 앱 S3 신원은 이 버킷에만 권한이 있다 |
| 설정 | `~/.config/qarness-web/local/stack.env`와 `secrets/`(디렉터리 0700, 파일 0600) |

## 처음 띄우기

1. 설정 디렉터리를 만든다. 인스턴스 UUID와 모든 비밀(DB 암호, JWT 서명 키, S3 관리·앱 자격, 일회성 설정 비밀)을
   새로 만든다. 이미 있는 파일은 건드리지 않는다. 옛 스택의 키나 파일을 복사해 넣지 않는다.

   ```sh
   python3 deploy/local/init_config.py
   echo "QW_BUILD_COMMIT=$(git rev-parse HEAD)" >> ~/.config/qarness-web/local/stack.env
   ```

2. 이미지를 빌드하고 띄운다. `init` 서비스가 스키마, 역할·권한 시드, 설치 행을 준비한 뒤 API가 뜬다.

   ```sh
   docker compose -p qarness-web-local --env-file ~/.config/qarness-web/local/stack.env \
     -f deploy/local/compose.yaml up -d --build --wait
   curl -s http://127.0.0.1:59010/ready   # {"state":"setup_required"}
   ```

3. 브라우저에서 `http://127.0.0.1:59010/setup`을 열고 `secrets/setup_secret`의 내용(43자)으로 첫 관리자를 만든다.
   첫 설정 화면과 API는 다음 변경에서 들어온다. 설정을 마치면 비밀 파일을 비운다(`: > .../secrets/setup_secret`).
   설정을 마친 뒤의 초기화는 이 파일을 읽지 않는다.

## 상태 확인

- `GET /health`: API 프로세스가 살아 있는지.
- `GET /ready`: DB 연결, 스키마 버전, 시드, 설치 행과 인스턴스 ID, 버킷 접근을 본다. 하나라도 실패하면 503
  `{"state":"unavailable"}`, 통과하면 설정 전 `setup_required`, 설정 후 `ready`다.
- 설정 전에는 `/ready`, `/health`, `/setup`, 정적 자산, `POST /api/v1/console/setup`만 통과한다. 그 밖의
  `/api/*`는 `409 SETUP_REQUIRED`, 그 밖의 화면은 `/setup`으로 303이다.

## 초기화 명령

`init` 서비스는 `python -m backend.scripts.init_stack --setup-secret-file /run/qarness-secrets/qw_setup_secret`을 실행한다.
이미지 진입점이 Compose 비밀(`/run/secrets`)을 앱 사용자만 읽는 사본(`/run/qarness-secrets`)으로 옮긴 뒤 앱 사용자로 실행한다.

| 종료 코드 | 뜻 |
| --- | --- |
| 0 | 성공(처음 설치, 설정 대기 유지, 이미 설정 완료, 비밀 교체) |
| 3 | 다른 스택이나 알 수 없는 DB다. 아무것도 쓰지 않았다 |
| 4 | DB의 인스턴스 ID가 `QW_INSTANCE_ID`와 다르다 |
| 5 | 설정 비밀 파일이 없거나 형식(패딩 없는 base64url 43자)이 틀렸다 |
| 6 | 비밀 교체를 거절했다(설정을 마쳤거나 계정이 있다) |

어느 경우든 실패하면 아무것도 커밋하지 않는다. 비밀 원문은 DB, 로그, 감사에 남기지 않고 SHA-256 digest만 저장한다.

### 설정 비밀을 잃어버렸을 때

설정 전이고 계정이 하나도 없을 때만 새 비밀로 바꿀 수 있다. 감사에 `setup.secret_replaced`가 남는다.

```sh
rm ~/.config/qarness-web/local/secrets/setup_secret
python3 deploy/local/init_config.py   # 빠진 setup_secret만 새로 만든다
docker compose -p qarness-web-local --env-file ~/.config/qarness-web/local/stack.env \
  -f deploy/local/compose.yaml run --rm init \
  python -m backend.scripts.init_stack --setup-secret-file /run/qarness-secrets/qw_setup_secret --replace-setup-secret
```

## 내리기

```sh
docker compose -p qarness-web-local --env-file ~/.config/qarness-web/local/stack.env -f deploy/local/compose.yaml down
```

`down -v`는 이 스택의 DB와 증거를 지운다. 다른 프로젝트 이름(특히 `qarness-controller`)으로 실행하지 않는다.

## 로컬 로그인 쿠키

`POST /api/v1/console/login`은 Origin을 확인하고 응답의 `accountId`로 로그인한 계정을 알려 준다.
`POST /api/v1/console/refresh`와 `POST /api/v1/console/logout`에는 같은 Origin과
`X-QA-User: <accountId>`를 보낸다. 페이지를 다시 열면 `GET /api/v1/console/me`에서 현재 사용자를 확인할 수 있다.

브라우저는 `__Host-qw_access`와 `__Host-qw_refresh`를 모두 `Secure`, `HttpOnly`,
`SameSite=Strict`, `Path=/`인 호스트 전용 쿠키로 받는다. Chromium처럼 루프백 HTTP에
`Secure` 예외를 적용하는 브라우저에서는 `http://127.0.0.1:59010` 또는
`http://localhost:59010`에서도 로그인할 수 있다. 실제로 접속할 주소와 포트를 `QW_PUBLIC_ORIGIN`에
설정한 뒤 같은 주소를 계속 사용한다. 루프백에서도 예외를 적용하지 않는 브라우저에서는 로컬 HTTPS를 사용한다.
[브라우저 쿠키의 Secure 속성](https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Cookies)
