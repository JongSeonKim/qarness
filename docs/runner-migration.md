# qarness-runner 이전 기록

- 소유자가 2026-12-15에 코드·이력 이전과 통합 CI를 마치기 전에 원격 `JongSeonKim/qarness-runner`를 직접 삭제했다. M5는 E05 「Runner 원격 저장소 삭제」에 기록된 이전 전 삭제 예외의 사후 검증이다. [기획 기준 `406ba3f`](https://github.com/JongSeonKim/qarness-bmad/commit/406ba3f90357effdfb08005d55a09bbef5231b55)
- 소유자는 이전 완료 후 원래 로컬 저장소 `~/VscodeProjects/qarness-runner`를 삭제했다. 이전 원본은 보관 중이며 무결성 검사를 통과한 백업 bundle `~/VscodeProjects/qarness-runner-backup-20261215/qarness-runner-all.bundle`로 확인한다. 같은 디렉터리에 `refs.txt`, `commit-map.txt`, 기존 계획 문서가 있다.
- 구 PR 대화와 Actions 실행 기록은 유실됐다. 현재 이전 결과의 근거는 아래 SHA 대응표, 기획 계약과 인계 기록, 통합 저장소의 동일 SHA CI다.
- 구 Actions 시크릿·변수·배포 키·웹훅과 Releases·포크·열린 PR·이슈 0건은 삭제 전 인계 메모와 E05 인계 대조 기록에 근거한다. 계정 GHCR 컨테이너 패키지 0건은 인계 시점의 계정 조회 결과다.
- 삭제 후에는 원격 전용 자격 증명·변수·배포 키·웹훅의 존재·폐기 여부와 PR 전용 커밋의 유무·내용을 독립적으로 검증할 수 없다.
- 이전 계획의 기획 기준은 `qarness-bmad@409f59e78aaa40bd24103364d8d6f3f18f28c516`이다. M1 구현은 `qarness-bmad@c81b6a2a03e8af18bc6aa361c08ded7526fc26fa`의 E05 「독립 빌드와 승격」과 스파인 「새 저장소의 최소 구조」를 대조했다.
- M2 CI 구현은 `qarness-bmad@f2e03bca270405b7604fa349b95b12656c644104`의 E05 「독립 빌드와 승격」을 대조했다. 컨트롤러 이미지의 빌드 정의는 [deploy/controller/Dockerfile](../deploy/controller/Dockerfile), CI 진입점은 [.github/workflows/ci.yml](../.github/workflows/ci.yml)이다.
- 병합 커밋 `933a83e`의 부모는 웹 `main@f0eca5b`와 경로를 재작성한 runner 브랜치 끝 7개다. 원본의 rebase 전 dangling 커밋 `afff3ad`는 범위에서 제외했다.
- gitleaks는 원본 runner 28커밋에서 0건이었다. 통합본의 최초 탐지 3건은 기존 웹 이력의 `1bfcd3a`에서 나온 공개 합성 시험 키다. 같은 커밋의 설명에 따르면 고정 문구에서 유도한 `test-` 키로 운영에서 거절되는 값이다. `f066c4d`로 원복돼 현재 트리에는 없다. 소유자가 확인한 fingerprint 3개만 예외에 추가했고, 통합본 전체 이력 재검사는 0건이다.

## M5 사후 검증

M3 공용 계약(#28), M4 지침 통합(#27), E01 사본 검사(#29)를 포함한 `main` 커밋은 `672e9363e8f2f0a4057f4a43e01a2c6376eecb7a`다. 이 SHA에서 시작한 push CI 실행 `49531499695`의 모든 작업이 통과했다. 아래 작업은 모두 같은 실행에 속한다. [main 통합 CI](https://github.com/JongSeonKim/qarness/actions/runs/49531499695)

| 항목 | 같은 실행의 증빙 |
| --- | --- |
| 실제 계약 후보 | 생성한 후보의 `contract_sha256`은 `81e4ab3b049d1297a54d19da83a580b59ef2bd985aa55eb75c8f1d1935da588e`다. 컨트롤러와 대몬은 이 후보로 각각 공통 시험 17건을 통과했다. 최종 작업이 대상 SHA와 후보 해시 일치를 확인했다. [후보 생성](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152496779960) · [컨트롤러 계약](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152496965073) · [대몬 계약](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152496965253) · [최종 대조](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152499323988) |
| 경계와 E01 사본 | `boundaries`에서 Import Linter, 저장소 경계, Alembic 기준 리비전을 검사했다. `Check E01 install script copies`에서 `host_verify.sh`, `path_pull.sh`, `socket_run.sh`의 원문 해시가 일치했다. [경계 및 E01 사본](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152496779937) |
| PostgreSQL과 Alembic | `controller-tests`에서 `QARNESS_WEB_TEST_POSTGRES=1`로 시험 104건을 통과했고 Alembic 드리프트 검사를 마쳤다. [PostgreSQL 및 Alembic](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152496779945) |
| 두 플랫폼 R5 | `linux/amd64`와 `linux/arm64`가 모두 같은 후보 해시를 사용했다. 레지스트리 이름 전환 직후·업로드 직전·스모크 종료 후 IPv4·IPv6 거절 카운터와 실제 GHCR 쓰기는 모두 0건이었다. [amd64 R5](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152497119490) · [arm64 R5](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152497119462) |

### 백업과 전체 이력 검사

백업 bundle의 SHA-256 `439dfd5d2d783513bba6b8a7aaa540d6e91211e3a53d7c29884096a0072096a4`를 기획 기록과 대조했다. 별도 임시 저장소에 모든 refs를 복원해 `git bundle verify`와 `git fsck --full`을 통과했고, 복원한 refs 9개가 bundle과 `refs.txt`에 일치했다. 복원본의 28개 원본 SHA는 아래 대응표와 일치하며, 대응하는 새 SHA 28개가 새로 가져온 `origin/main@672e936`의 조상임을 확인했다.

복원본의 로컬 태그는 0건이었다. 기준 커밋 `672e936`에서 구 저장소 URL과 `ghcr.io/jongseonkim/qarness-runner/...`의 구 게시본 경로를 가리키는 활성 참조도 0건이었다.

두 로컬 스캔은 CI와 같은 고정 이미지 `ghcr.io/gitleaks/gitleaks@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f`에서 `gitleaks git --log-opts=--all --redact`로 실행했다.

| 대상 | Gitleaks 스캔 로그 | 미해결 탐지 |
| --- | --- | --- |
| 원본 bundle 임시 복원본의 전체 refs | `28 commits scanned`, `no leaks found` | 0건 |
| 통합 저장소의 전체 refs(M5 문서 커밋 전 `main@672e936`) | `106 commits scanned`, `no leaks found` | 0건 |

같은 main push CI의 전체 이력 Gitleaks 작업도 통과했다. [CI 비밀 검사](https://github.com/JongSeonKim/qarness/actions/runs/49531499695/job/152496779965)

## 원본과 재작성 SHA

백업의 `commit-map.txt`에 기록한 28개 대응이다.

| 원본 SHA | 재작성 SHA |
| --- | --- |
| `09b5299a08e22941f591d473245870b232d8edf0` | `379c43744bed138075ede5c910e8091b4121acae` |
| `0fedcf2befba8e86b9724191c315496f17135ea2` | `939c2513deb686c13a18126614329afe512a1b81` |
| `1df1bda8c1d42ee65fa6d48308ec1cee00a698a1` | `d782ab1ca96c85caae8eb12c90c0710172b064db` |
| `322991d3ea74d7c19e90ff790753842d2ce4d934` | `5252ddcb93458104fd981930b3c6f203bd5ffeed` |
| `333c1b4b159de7f168296cf7fb658ba044212f95` | `1f518f5c9bdbf3ec91b22a5b73584811c28a0fa2` |
| `36612ff25ac1ef0ce8e70484166bcc728e1b24f0` | `6f82d25ac9fcfaa1a0f9c4288e267327ffff926a` |
| `39ec9413deff9658da39e6bf422f4bd0b68817c8` | `6eaa95acdb9945a89568fc2831df125ff4e300c0` |
| `3d241004bd054665f8461ae02217a4f14792e846` | `f0791a62b14b394453eda89b3d8c2508f2b94b45` |
| `4efbce36e6bbbf117f1e6a76c4251317c1db6316` | `0201692320519eabb99f1752587e9e2469ce87e8` |
| `5a98a591c5193beb218f8fa49a122823284311fe` | `feee0d8f2e4b396ad1c16bb2f392d086815bebd9` |
| `62e401574f93b3076d120e6ad80bc6869610a8f2` | `78504b92584a3a027f9508272b9c5a69a62b89b6` |
| `62f4242f62b0a1e71f249ade48ad8d798d56af0f` | `6b42ba7931a02617d756966ec401243b09272c3a` |
| `66d9ce62cdece1dec46af2e49bcbafe8ffa1b93a` | `2891c2fffe316e151657c6461f2a24370e0598d7` |
| `763754dd176740c772d225f0fbbd6cde6b9f1b84` | `528bb210629abb3c0f31352457c41f93a2d83e7c` |
| `7f11bbfb92486c072e406aa825d0df084a244b91` | `a9cbebe046a46c77a1cd389a14b341c679c40b3e` |
| `805d895db430b22665c8184524496a42df309e65` | `f885b5b11c185eda4a780159ac13066d5383c22e` |
| `833a88460ff5b9f48ffef48597961972f581ca65` | `ab8454c7392acbcaeb25c3d9e7574acb342a4bbd` |
| `8876a75bdeb5548b74f062c1f98190e2f581d31b` | `bc74d9f05327d6ddfd2d47a1746e01e8dd022a9a` |
| `8896640da3516654fdba8739f52cc5c89a80bd7b` | `548eb18b46923ad488fa9b6bc3e33e14f8c0c690` |
| `8ccc84df155af65d1059894daf3c0e485aa5faa4` | `b17e3f8aa6edab775d4c4d5080f985b1bcc285a5` |
| `907de306317d39f2d68be41d620dd3eef31a2a26` | `1a01551be46820ecf9619d114bd9ac9409f50c78` |
| `92023d3afc0dd48044b7c6f3028e91b9df221487` | `5c03494dd9eaa8460ab370eb7113fd0bc79db0d0` |
| `af2661877c71d2b85911600aff49646117b96286` | `a9801a14a3e6e89bbf1bac9809e9149299e9313d` |
| `b1c881c4bf75271296e65a5a600c043fa45ac427` | `04cebef4794cfb09d0e64d6fafdcdedee07ecd77` |
| `b2e17310bb3fdf23c102182e5fe5ba836cb50d2a` | `baafb3ee95a5c9adea0cdcf8cd7fa2e81093a1ff` |
| `ca1d8e59ff0ee2d378a3da80fc1cbce3d9ffa210` | `c2d8b8ddbaa0fe0207750c679dda8a5a58cac473` |
| `dad29d75ea8b7b79ddc15f121ba3a80ea1220c38` | `5c4540bd805028f2db925c6f202bf98c1c4b7086` |
| `ef5e610d8defcbeac595a462268820afe7e47684` | `f5e4c01a403ec9e3eed4f4c1532c74782702acc4` |

## 경로 대응

| runner 원본 | 이전 경로 | 이후 처리 |
|---|---|---|
| `daemon/qarness_daemon/` | `daemon/qarness_daemon/` | 그대로 |
| `runner/qarness_exec/` | `daemon/qarness_exec/` | 그대로 |
| `deploy/qarness_release/` | `protocol/qarness_release/` | M3에서 `protocol/qarness_protocol/`로 흡수. M3 전까지 공용 패키지로 취급하고 다른 내부 패키지와 DB·웹 프레임워크 import를 금지 |
| `deploy/images/daemon/` | `deploy/daemon/images/daemon/` | 경로 참조 수정 |
| `workers/` | `workers/` | 그대로 |
| `tools/smoke/` | `deploy/daemon/smoke/` | E01 사본 경로 수정. `contract_sha256` 0 해시는 M3에서 교체 |
| `tools/images.py`, `tools/release_sign.py` | `deploy/daemon/` | 이미지·서명 보조 도구(개인 키 없음). M3(`1e493cc`)에서 독립 승인 해시 방식으로 전환하며 `deploy/daemon/release_sign.py`를 삭제 |
| `tools/vault_blocks.py` | `deploy/daemon/vault_blocks.py` | M4에서 해시 기반 대조로 변경 |
| `tests/release/host_verify.sh`, `tests/install/*.sh` | `daemon/tests/e01/` | 파일명 그대로 |
| `tests/release/test_*.py` | `protocol/tests/` | |
| `tests/daemon/`, `tests/test_runtime_imports.py` | `daemon/tests/` | `tools.boundary`의 시험 도우미는 M1에서 `daemon/tests/` 아래 도우미로 옮긴다 |
| `tests/test_image_tool.py` | `deploy/daemon/tests/` | |
| `tools/boundary.py`, `tests/boundary/` | `deploy/daemon/legacy/` | M1에서 Import Linter로 대체하고 삭제 |
| `.github/workflows/ci.yml` | `deploy/daemon/legacy/ci.yml` | 비활성 위치(`.github/` 밖이라 `pull_request` 트리거가 살아나지 않음). **M2에서** `daemon-ci.yml`로 다시 작성하며 삭제 |
| `pyproject.toml` | `daemon/pyproject.toml` | 워크스페이스 멤버로 수정 |
| `AGENTS.md`, `README.md` | `daemon/` | M4에서 통합 후 삭제 |
| `uv.lock`, `.python-version`, `.gitignore`, `.dockerignore`, `CLAUDE.md` | **제외**(병합 트리에서 뺌) | 루트 파일로 통합 |

병합 트리에서 뺀 원본 파일은 `uv.lock`, `.python-version`, `.gitignore`, `.dockerignore`, `CLAUDE.md`다. 해당 파일의 이력은 재작성된 커밋에 들어 있다.
