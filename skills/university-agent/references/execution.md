# 실행 경로

학교·에타 데이터 작업은 설치된 Python 실행기와 Provider로 수행한다. Codex의 Browser Computer Use,
Playwright, 화면 클릭·스크린샷 순회는 기본 조회 경로에 포함하지 않는다. 사용자가 실제 화면 조작을
명시한 작업에서만 해당 도구를 사용한다. HTTP 응답의 HTML 양식은 기존 코드로 읽는다.

| 요청 | 실행 경로 |
| --- | --- |
| 연결 상태 | `scripts/setup_turtleneck.py --status` |
| 학교 로그인·갱신 | `scripts/sync_tls.py --connect` 또는 `--ensure --metadata-only` |
| 최신 제출·시청 상태 | `scripts/academic_watch.py --daily-report` |
| 과제·공지·자료·강의 | `scripts/run_agent.py`의 기존 조회 명령 |
| 이전에 받은 자료 | `run_agent.py source-library --query "검색어"` |
| 과제 제출 | `scripts/submit_tls_assignment.py`로 양식 확인 후 승인된 전송 |
| 강좌·활동·퀴즈 관리 | 기존 `tls-activity-*`, `tls-quiz-question-*`, 강좌 관리 실행기 |
| 자율강좌 백업 파일 등록·복구 | `run_agent.py tls-backup-restore --backup <로컬 .mbz> --course-url <확인된 강좌 URL> --apply [--execute] [--allow-content]` |
| 에타 조회·수정 | `integrations/everytime/scripts/` 실행기와 승인 계약 |
| 성적표·졸업·시간표 계산 | `run_agent.py gradkuya` |
| 시험 풀이 화면 | 기존 `scripts/exam_web.py` |

`--help`와 해당 기능 참조 문서를 먼저 확인해 이미 구현된 명령을 찾는다. 지원되지 않는 양식,
세션 만료, 서버 대기, 다운로드 제한은 실행기가 반환한 원인으로 안내한다. 오류를 보고 자동으로
브라우저 순회를 시작하거나 엔드포인트를 추측하지 않는다. 로그인 재연결은 기존 보안 폼을 연다.

실행 규칙은 이 문서만으로 강제하지 않는다. 실행기와 원격 변경 스크립트는 공통 실행 가드를 먼저
통과해야 한다. `--apply` 없는 원격 변경, 확인 없는 복구·제출, 명령 인자로 전달된 비밀번호·쿠키·세션·토큰은
실행 전에 차단된다. 가드가 막은 작업을 다른 스크립트나 브라우저 클릭으로 우회하지 않는다.

로그인 폼·웹 시험·자료 대시보드의 화면 표시는 유지한다. 실행 중인 보조 앱이 로컬 화면 요청을
받으면 앱 내부 창에 표시하고, 보조 앱이 응답하지 않으면 기본 브라우저로 연다. 앱 설치 표식만으로
현재 실행 중이라고 가정하지 않는다. 화면 열기 요청, 실제 페이지 접근, 인증 완료를 각각 확인한다.
에타 공식 로그인·2차 인증은 기존 공식 브라우저 절차를 사용한다.

자율강좌 백업 등록·복구는 브라우저, Finder/파일 탐색기, 화면 클릭을 사용하지 않는다. 사용자가
지정한 로컬 `.mbz` 경로를 Python이 검증한 뒤 저장된 학교 세션으로 업로드하고, 관찰된 Moodle
복구 엔드포인트와 CSRF 값으로 각 단계를 POST한다. 파일 경로가 없거나 백업 검증이 실패하면
디렉터리를 열어 대체하지 않고 중단한다. `--apply`는 업로드·복구 준비, `--execute`는 최종
복구 실행이므로 두 단계 모두 사용자 승인이 있는 경우에만 사용한다. 활동·파일이 포함된
백업은 기본적으로 거부하며, 비어 있는 소유 자율강좌에 넣을 때만 `--allow-content`를 함께
지정한다. 콘텐츠 복구 실행 전 대상 강좌에 기존 활동이 있으면 자동으로 중단한다.

`webOpened: false`여도 `webUrl`이 반환되면 같은 서버의 링크를 안내한다. 이미 준비된 시험을 위해
서버를 다시 시작하지 않는다. `displayTarget`은 `companion` 또는 `browser`이고,
`displayRequested`는 열기 요청 여부다. `opened`는 시험 페이지의 실제 GET 확인 결과다.
