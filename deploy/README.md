# 개발용 Docker 스택

저장소 루트에서 실행한다. 두 스택의 공개 포트는 모두 루프백에 바인딩하며 자격 증명은 로컬 전용이다.

## 로컬 개발

```sh
BUILD_COMMIT="$(git rev-parse HEAD)" docker compose -f deploy/compose.local.yml up -d --build --wait
docker compose -f deploy/compose.local.yml down
```

브라우저에서는 http://qarness.localhost:59010 에서 콘솔을 연다. 컨테이너 생존과 웹 진입 상태는 각각 `/health`와 `/ready`에서 확인한다.
새 설치에서 `/ready`가 `admin_required`를 반환하면 컨트롤러에서 첫 관리자를 만든다.

```sh
docker compose -f deploy/compose.local.yml exec controller qarness users create --role admin --email owner@example.org
```

암호는 터미널의 비표시 프롬프트에 입력한다. 로그인 쿠키의 서명키는 로컬 컨트롤러 컨테이너가 생성하고, 컨테이너를 재생성하면 다시 로그인한다.

마지막 관리자 암호를 복구하려면 출력이 기록되지 않는 전용 터미널에서 다음 명령을 실행한다. CLI는 재설정이 커밋된 뒤에만 임시 암호를 표시한다.

```sh
docker compose -f deploy/compose.local.yml exec controller qarness users reset-password --email owner@example.org
```
PostgreSQL은 59011, SeaweedFS S3는 59012 포트를 사용한다. S3는 시작할 때 `qarness-web-evidence` 버킷을 만든다.
로컬 컨트롤러는 빈 DB에 `alembic upgrade head`를 실행하고 `0001` 파일의 SHA-256을 DB에 기록한 뒤 API를 띄운다.
다시 시작할 때 DB의 기록이 없거나 현재 파일의 SHA-256과 다르면 기동을 중단하고 재구축 명령을 출력한다.

출시 전 기준 리비전 `0001`을 수정한 뒤에는 아래 명령으로 로컬 스택을 재구축한다. DB, S3, 배포 저널 볼륨의 로컬 데이터가 삭제된다.

```sh
docker compose -p qarness-web-local -f deploy/compose.local.yml down -v && docker compose -p qarness-web-local -f deploy/compose.local.yml up -d --build --wait
```

`0001` 동결과 동결 이후 CI 대조는 첫 운영 배포 때 소유자가 승인한 서명 배포 기록을 기준으로 도입한다.

## 인스턴스 격리

로컬 Compose와 CI는 전용 증거 버킷의 `.qarness/installation-id` 객체를 한 번 생성한다. 객체 본문은 줄바꿈 없는 `INSTANCE_ID` 문자열이다. 다른 환경에서는 전용 버킷을 만드는 배포 주체가 표식을 작성하고 컨트롤러에 읽기 권한을 부여한다. 진입 점검은 표식이 일치해야 통과한다. 성공한 표식 확인은 프로세스 안에서 30초 동안 다시 쓰고, `/ready`와 시스템 점검은 늘 새로 읽는다.

컨트롤러는 DB 인스턴스 ID나 버킷 표식을 확인할 수 없으면 진입을 차단한다. 인스턴스 ID 불일치와 버킷 확인 실패는 구조화 로그에 남긴다.

## 접속자 주소

로그인과 PC 등록·인증의 IP별 한도는 기본으로 연결의 상대 주소를 센다. 모든 요청이 프록시를 거치는 배포에서는 프록시가 접속자 주소를 넣는 헤더 이름을 `CLIENT_IP_HEADER`에 설정한다. 접속자가 직접 보낸 값을 프록시가 덮어쓰는 헤더만 쓴다. 컨트롤러에 직접 접속할 수 있는 환경에서는 비워 둔다. 헤더가 없거나 여러 개이거나 IP 주소가 아니면 연결의 상대 주소를 쓴다. IPv6 주소는 /64 단위로 센다.

## SUT 테스트 계정

`SUT_SECRET_VERSIONS`에 웹 참조 이름과 현재 버전 UUID의 대응을 JSON 객체로 설정한다. 예를 들어 `secret://QA_ACCOUNT`에는 `QA_ACCOUNT` 키를 사용한다. `SUT_SECRET_DIRECTORY`는 기본 `/run/secrets`이며, 이 디렉터리의 `sut_<UUID>` JSON 파일을 컨트롤러에 읽기 전용으로 제공한다.

파일에는 `instanceId`, `projectId`, `targetName`, `url`(주소 원문), `kind`, `version`과 `credentials`를 제공한다. `credentials`는 `account`의 경우 `username`과 `password`, `api_key`의 경우 `apiKey`를 담는다. 계정을 교체할 때는 새 UUID로 파일을 만든 뒤 대응을 변경한다. 새 SUT 저장부터 해당 UUID를 연결한다.

## 공개 설치 안내

`QARNESS_INSTALL_GUIDE_URL`에 공개 HTTPS 주소를 설정하고 컨트롤러를 재시작하면 `/settings/help#s-install`에 링크와 호스트가 표시된다. 설정을 삭제하면 링크가 사라진다. 배포 환경에서 `QARNESS_INSTALL_GUIDE_OPERATOR`와 `QARNESS_INSTALL_GUIDE_CHANGE_ID`로 운영자 이름과 변경 요청 UUID를 전달할 수 있다.

컨트롤러는 참조용 지문과 변경 결과를 `QARNESS_INSTALL_GUIDE_AUDIT_FILE`에 추가하고 DB가 준비되면 S13 감사에 반영한다. 로컬 Compose는 `controller_state` 볼륨에 파일을 보관한다. 배포에서 컨트롤러를 교체하더라도 재시도할 수 있도록 해당 경로를 쓰기 가능한 영속 저장소에 유지한다.

## PostgreSQL 테스트

```sh
docker compose -f deploy/compose.ci.yml up -d --wait
QARNESS_WEB_TEST_POSTGRES=1 uv run pytest
docker compose -f deploy/compose.ci.yml down -v
```

테스트용 PostgreSQL은 59432, S3는 59333 포트를 사용한다. 테스트 데이터는 컨테이너가 종료될 때 사라진다.

## 소유자용 시험 앱

Mac에서 Docker를 실행하고 Fly 전용 앱과 Supabase 자격을 준비한다. 아래 명령을 하나씩 실행해 프롬프트에 첫 관리자 이메일과 암호를 입력한다. 입력값은 터미널에 표시되지 않으며 명령 줄과 셸 기록에 남지 않는다. 암호는 영문과 숫자를 포함한 8~64자 한 줄이다.

```sh
security add-generic-password -U -a qarness-preview -s qarness-preview-admin-email -w
security add-generic-password -U -a qarness-preview -s qarness-preview-admin-password -w
```

저장소 루트에서 `uv run deploy/preview.py`를 실행한다. 기본 대상은 최신 `origin/dev`이고, 커밋 SHA를 붙이면 해당 커밋의 코드와 예시를 쓴다. 처음 설치하거나 스키마 구조가 바뀌면 Mac에서 배포 이미지로 첫 관리자와 예시 프로젝트를 등록한다. 루프백 임시 HTTPS 서버를 닫은 뒤 Fly 앱을 가동한다. `--reset`은 대상 확인 후 전용 스키마 데이터와 버킷의 증거를 비우고 다시 등록한다.

신규 설치와 이미지 교체 모두 공개 주소에서 이미지에 해당하는 SHA, 준비 상태, 관리자 로그인과 계정 조회, 로그아웃을 확인한다. 성공하면 주소와 전체 SHA에 이어 `initialized` 또는 `image_replaced`가 한 줄에 나온다. 브라우저에서 로그인해 예시 프로젝트의 TC 3개와 Tool 2개를 열어 본다.

실패하면 출력된 단계와 사유 코드를 확인한다. 대상 불일치나 잠금 경합은 대상 설정을 확인하거나 진행 중인 배포가 끝난 뒤 다시 실행한다. `baseline_digest_unreadable`은 대상을 확인한 뒤 `--reset`으로 복구한다. 앱 DB 자격 확인이 실패하면 키체인에서 기존 역할의 자격을 확인한다. 초기화 중 끊겼다면 수정한 커밋으로 같은 명령을 실행한다. 전용 스키마와 버킷을 비운 뒤 다시 설치한다.

이미지만 교체할 때 `public: admin_credentials_rejected (401)`가 나오면 웹에서 쓰는 현재 관리자 이메일과 암호를 키체인에 저장하고 같은 명령을 다시 실행한다. 이미지 교체 실패 시 완료 기록과 기존 데이터가 유지된다.
