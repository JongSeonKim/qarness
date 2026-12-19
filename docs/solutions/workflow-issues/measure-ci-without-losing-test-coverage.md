---
title: CI 시간을 줄이면서 시험의 결함 검출력을 보존한다
date: 2026-12-19
category: workflow-issues
module: GitHub Actions와 시험 인프라
problem_type: workflow_issue
component: development_workflow
severity: high
applies_when:
  - CI 병목을 줄이거나 시험 자원을 공유할 때
  - 불안정하거나 중복으로 보이는 시험을 고칠 때
tags: [github-actions, pytest, xdist, postgresql, vitest, mutation-testing]
---

# CI 시간을 줄이면서 시험의 결함 검출력을 보존한다

## 배경

CI 시간을 줄이는 변경은 **가장 늦게 끝나는 필수 잡의 경과 시간**과 **기존 결함을 여전히 잡는지**를 함께 봐야 한다. #56의 작업에서는 검사 범위와 필수 잡을 보존하고, 일괄 재시도·타임아웃 완화·skip 없이 변경별로 실측했다. 시작 실행은 전체 455초에 시험 한 건이 실패했고, 해당 잡만 재실행했을 때 `controller-tests`는 379초였다. 종료 시점 main 실행은 전체 155초에 성공했고 두 시험 샤드는 각각 103초와 110초였다. 실패한 전체 실행과 성공한 전체 실행의 비교는 전후 규모를 보여준다. 성공한 전체 실행끼리 통제해 얻은 개선율은 확인하지 못했다. [#56 종료 댓글](https://github.com/JongSeonKim/qarness/issues/56#issuecomment-7856824707) · [시작 실행 1차](https://github.com/JongSeonKim/qarness/actions/runs/50307376268/attempts/1) · [시작 실행 재실행](https://github.com/JongSeonKim/qarness/actions/runs/50307376268/attempts/2) · [종료 실행](https://github.com/JongSeonKim/qarness/actions/runs/50413909015)

## 방법

### 잡과 시험에 걸린 시간을 따로 잰다

- 기준 SHA와 변경 SHA, 성공 여부, 러너 코어·워커 수, 시간 기록에 따른 샤드 배정, 캐시 적중 여부를 적는다. 전체 워크플로, 가장 느린 샤드, 잡 안의 서비스 준비와 pytest 시간을 각각 재고, 시험별 비교에는 setup·call·teardown의 합을 쓴다. 이 합계의 단위인 작업자초는 여러 워커의 경과 시간을 더한 값이다. [#61 측정](https://github.com/JongSeonKim/qarness/issues/61#issuecomment-7852461496) · [#70 반복 측정](https://github.com/JongSeonKim/qarness/pull/70)
- 로컬에서는 같은 조건에서 전후·후전 순서로 반복하고, 러너에서도 잡 전체의 변화가 재현되는지 본다. 이미지 캐시는 최초 적재와 적중을 나눠 보고, 서비스 이미지는 pull과 압축 해제 뒤 각 서비스가 healthy에 도달하는 시각까지 잰다. 여러 작업이 겹치므로 단계별 절감의 합을 잡 절감으로 계산할 수 없다. [#60 캐시 측정](https://github.com/JongSeonKim/qarness/issues/60#issuecomment-7846860862) · [#73 서비스 계측](https://github.com/JongSeonKim/qarness/pull/73) · [#79 이미지 실험](https://github.com/JongSeonKim/qarness/pull/79)
- 시간 예산과 진단용 계측의 오류는 경고로 드러내고 원래 검사나 서비스 기동의 결론을 보존한다. 시계 읽기, 기록이나 요약 쓰기 실패를 검사 성공·실패 양쪽에 주입해 원래 종료 코드나 예외가 전달되는지 본다. 반대로 필수 샤드의 완료 보고서는 검사 결과를 입증하는 자료이므로 보고서가 빠지거나 맞지 않으면 집계가 실패해야 한다. [#68 시간 예산](https://github.com/JongSeonKim/qarness/pull/68) · [#73 계측 실패 시험](https://github.com/JongSeonKim/qarness/pull/73) · [#67 샤드 집계](https://github.com/JongSeonKim/qarness/pull/67)

### 공유 자원의 격리와 실행 경계를 확인한다

- 워커 DB에서 행을 지운 뒤에도 PostgreSQL 세션의 advisory lock, `lock_timeout`, 임시 테이블이 물리 연결에 남을 수 있다. `tests/support/database.py`는 풀 반환 시 rollback 뒤 `DISCARD ALL`을 실행하고, 서버가 폐기한 prepared statement를 재사용하지 않도록 SQLAlchemy와 asyncpg의 관련 캐시를 끈다. 풀에서 `detach()`한 연결은 풀 항목을 떠나므로 실제 DBAPI 연결로 추적을 이어가고, 정상 종료 시 추적에서 제거한다. 미반환·미종료 연결은 시험 정리에서 닫는다. 격리 회귀 시험은 [test_worker_reset.py](../../../tests/integration/database/test_worker_reset.py)에 있다. [#62](https://github.com/JongSeonKim/qarness/pull/62)
- FastAPI 앱과 S3 클라이언트를 공유할 때는 앱 상태·의존성 오버라이드·미들웨어·OpenAPI 캐시의 초기화와 다음 시험의 설정 연결을 함께 검증한다. 수명주기·라우팅·저장소 장애처럼 공유가 검증 대상을 가리는 시험에는 독립 구성을 쓴다. 경량 Argon2 설정은 pytest 픽스처에 한정하고 운영 설정을 쓰는 단위 시험과 실제 관리자 CLI 경로를 유지한다. [#63](https://github.com/JongSeonKim/qarness/pull/63)
- 동시성 시험에서는 자식 프로세스가 준비됐다는 신호를 받은 뒤 관찰 창을 연다. 첫 관리자 시험은 두 CLI의 암호 확인 프롬프트가 도착한 뒤 4초 동안 동시 잠금 대기를 관찰한다. 시작 전에 정한 15초 절대 마감을 기동·관찰·종료의 각 단계에 적용한다. 한쪽 CLI 기동을 5초 늦춘 재현은 통과했고, 기동과 종료 지연을 합쳐 15초를 넘긴 재현은 실패했다. 관찰 제한을 20초로 늘리는 안은 닫았다. [#64 재현](https://github.com/JongSeonKim/qarness/pull/64) · [#55 종료 댓글](https://github.com/JongSeonKim/qarness/pull/55#issuecomment-7856824047)

### 빨라진 경로에서 실패가 전달되는지 확인한다

- xdist에서는 모든 시험 본문이 통과한 뒤에도 워커가 실패할 수 있다. `pytest_sessionfinish`의 늦은 실패는 xdist가 부모에게 성공을 알린 뒤에 일어날 수 있고, 최종 pytest 반환값을 성공으로 기록한 직후에도 프로세스가 강제 종료될 수 있다. `ControllerShard.finish`는 xdist 정리가 끝난 뒤 워커의 최종 반환 기록과 로컬 프로세스 종료 코드가 둘 다 0인지 확인한다. 하나라도 없거나 실패하면 샤드가 실패하고 성공 보고서와 다음 실행의 시간 기록이 남지 않는다. 집계는 같은 수집 목록을 기준으로 각 노드가 두 샤드에서 합쳐 정확히 한 번 완료됐는지 확인한다. pytest·xdist·execnet을 올릴 때 [샤드 회귀 시험](../../../tests/unit/ci/test_controller_shard.py)의 늦은 실패, 기록 누락, 기록 직후 강제 종료 사례를 다시 확인한다. [#67](https://github.com/JongSeonKim/qarness/pull/67)
- PR 경로 선택에서는 생략해도 안전하다고 확인한 경로만 명시한다. `.github/scripts/ci_paths.py`의 `scopes`는 분류되지 않은 경로가 하나라도 있으면 전체 검사를 선택한다. 알려진 경로와 섞인 변경도 확인한다. main과 merge group의 전체 검사 조건은 유지한다. 새 문서 디렉터리도 명시적으로 분류하기 전에는 전체 검사 대상이다. [#69](https://github.com/JongSeonKim/qarness/pull/69)
- 시험을 고치거나 합칠 때는 임시 복제본에서 같은 결함을 전후에 하나씩 주입하고 **어떤 계약을 어느 시험이 여전히 잡는지** 비교한다. 실패 건수는 매개변수 병합으로 달라질 수 있다. 실행 줄 집합이 같아도 입력·응답·권한의 단언은 달라질 수 있으므로 커버리지로 결함 검출력을 대신 판단할 수 없다. [#72 변이 비교](https://github.com/JongSeonKim/qarness/pull/72) · [#78 변이 비교](https://github.com/JongSeonKim/qarness/pull/78)

## 판단 근거

| 변경 | 관측 결과와 판단 |
| --- | --- |
| 워커 DB 재사용 | 로컬 전체 pytest는 64.98초에서 최종 56.79초, CI 잡은 성공 재실행 379초에서 354초로 줄었다. 로컬 대비 CI 효과는 작았고 초기 목표에는 미치지 못했다. [#62](https://github.com/JongSeonKim/qarness/pull/62) · [#57 실측](https://github.com/JongSeonKim/qarness/issues/57#issuecomment-7844325961) |
| 앱·S3 재사용, 경량 Argon2, xdist 배정 변경 | DB 재사용 뒤 354초였던 CI 잡이 이 묶음과 동시성 시험 복구 뒤 135초가 됐다. 앱 재사용과 Argon2 각각의 CI 효과는 분리해 확인하지 못했다. [#63](https://github.com/JongSeonKim/qarness/pull/63) · [복구 실행](https://github.com/JongSeonKim/qarness/actions/runs/50331305640) |
| 설치 wheel 병렬화와 서비스 준비 중첩 | wheel 잡은 119초에서 88초로 줄었다. 로컬 macOS의 wheel 시험 자체는 35.30초에서 11.55초로 줄었지만 그 수치로 CI 잡 시간을 예측할 수 없다. 2 vCPU 러너에서 같은 시험 구성의 controller pytest도 연속 실행에서 73.5초와 90.8초로 달랐다. [#65](https://github.com/JongSeonKim/qarness/pull/65) · [#59 실측](https://github.com/JongSeonKim/qarness/issues/59#issuecomment-7846363972) |
| 검사 병렬화, BuildKit 캐시, 컨트롤러 샤딩 | 이미지 잡은 기준 49초, 캐시 적재 103초, 적중 32초였고 검사 잡은 기준 68초에서 후속 실행 54초·70초로 흔들렸다. 당시 전체 시간은 시험 잡이 좌우했다. 샤딩 뒤 관측한 전체 시간은 142~154초였다. 시간 기록으로 배정한 실행에서도 샤드 사이에 18초 차이가 났다. [#66](https://github.com/JongSeonKim/qarness/pull/66) · [#60 실측](https://github.com/JongSeonKim/qarness/issues/60#issuecomment-7846860862) · [#61 실측](https://github.com/JongSeonKim/qarness/issues/61#issuecomment-7852461496) |
| 시험 준비·중복 정리 | 정상 샤드 보고서 재사용, 오류 페이지 최소 시드, 도움말 별칭 행렬 병합, 시간 파서와 잡 연결 시험 분리, 초기 Git 저장소 복사는 대상 비용을 줄이는 변경이었다. 전체 CI 단축은 변경별로 확인하지 못했다. 순서·작업자 배치에 따라 재사용률과 벽시계 시간이 달라진다. [#70](https://github.com/JongSeonKim/qarness/pull/70) · [#71](https://github.com/JongSeonKim/qarness/pull/71) · [#72](https://github.com/JongSeonKim/qarness/pull/72) · [#74](https://github.com/JongSeonKim/qarness/pull/74) · [#75](https://github.com/JongSeonKim/qarness/pull/75) |
| 설치 프로세스 공유와 경량 이미지 | wheel 프로세스 공유는 대상 작업자초를 13.9% 줄였으나 전체 wheel 중앙값은 10.23초에서 10.43초로 늘어 닫았다. SeaweedFS 경량 이미지는 로컬 준비 시간을 8.55초에서 7.56초로 줄였지만 PostgreSQL 이미지 pull이 마지막인 잡도 있었고, 별도 게시·관리 비용을 감안해 닫았다. GitHub 러너에서 후보 이미지의 이득은 확인하지 못했다. [#76 종료 댓글](https://github.com/JongSeonKim/qarness/pull/76#issuecomment-7856154115) · [#79 종료 댓글](https://github.com/JongSeonKim/qarness/pull/79#issuecomment-7856576055) |

## 적용 범위

- CI 병목을 겨냥한 변경은 가장 느린 필수 잡이나 전체 실행의 이득이 편차 안에 묻히면 채택 근거가 부족하다. 새 캐시나 공유 프로세스처럼 관리할 상태가 늘면 이득을 확인한 뒤 도입한다.
- 시험 감사 당시에는 샤드 완료 보고서의 노드별 시간을 합산하고 느린 파일부터 계약을 확인했다. 감사에 사용한 마지막 실행에서 상위 20% 노드가 약 68%의 작업자초를 차지했다. 명확히 안전하게 삭제할 고비용 시험 파일은 확인하지 못했다. 실제 CLI·TLS·TTY 경계와 라우트별 권한 검사는 입력이 겹쳐도 각 경로의 결함을 잡는다. [감사에 사용한 실행](https://github.com/JongSeonKim/qarness/actions/runs/50381336294) · [#61 측정](https://github.com/JongSeonKim/qarness/issues/61#issuecomment-7852461496)

## 결함 검출력 비교 사례

- **프로젝트 조회.** #77에서 프로젝트 캐시를 먼저 채운 승인 시험은 PR 검사 통과 후 병합됐다. 이후 프로젝트 조회를 끄는 변이를 넣자 계속 통과했다. #78 리뷰 당시의 변경도 일반 사용자 조회와 지정 프로젝트 조회를 차단하는 결함을 놓쳤다. 최종 시험은 빈 QueryClient에서 시작해 실제 화면의 `GET /projects` 요청을 MSW로 응답하고 [waitForProjects](../../../frontend/src/test/wait-for-projects.ts)로 조회 처리를 기다린다. 로딩을 검증할 때는 요청이 도착한 뒤 응답을 보류한다. 최종본은 조회 차단·빈 프로젝트 ID 요청을 잡았고, 응답을 1.2초 늦춰도 기존 화면 검증은 통과했다. [#77](https://github.com/JongSeonKim/qarness/pull/77) · [#78](https://github.com/JongSeonKim/qarness/pull/78)
- **도움말 별칭.** 감사에서는 상태 조회를 금지하는 시험이 조회 결과만 바꿔 같은 URL과 메서드를 반복하는 점을 발견했다. #72는 해당 중복을 합치고 조회 금지와 메서드·URL 조합을 보존했다. 같은 변이를 전후에 한 번씩 적용했을 때 리다이렉트 상태 코드와 쿼리 전달 결함은 별칭 시험이 계속 잡았다. `Cache-Control`을 지운 변이는 별칭 시험에서 전후 모두 통과했고, 별도로 유지한 진입 게이트 시험 6건에서 전후 모두 실패했다. [#72 측정과 변이 표](https://github.com/JongSeonKim/qarness/pull/72)

## 관련 자료

- [#56 작업 원칙과 종료 댓글](https://github.com/JongSeonKim/qarness/issues/56#issuecomment-7856824707)
- [저장소의 PR 검증 절차](../../../AGENTS.md#절차-규칙)
