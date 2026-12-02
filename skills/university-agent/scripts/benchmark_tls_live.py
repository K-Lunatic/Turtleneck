"""Two controlled read-only TLS runs. Persist aggregate measurements only."""
from contextlib import closing, redirect_stdout, redirect_stderr
from io import StringIO
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'scripts'), str(ROOT / 'tests')]
import sync_tls
from providers.moodle_provider import MoodleTLSProvider
from providers.moodle_session import MoodleSession
from providers.request_metrics import RequestMetrics
from storage.local_db import LocalDatabase
from features import sync_policy
from test_tls_optimization import load_baseline


def main():
    if any(argument in {'-h', '--help'} for argument in sys.argv[1:]):
        print('usage: benchmark_tls_live.py')
        print('  Runs the controlled read-only TLS benchmark with stored credentials only.')
        return 0
    auth_metrics = RequestMetrics()
    # Use the same stored-only gate as production sync. A missing/empty password
    # must fail before any network login attempt or browser form can be opened.
    try:
        username, session = sync_tls._login_with_retries(
            os.environ.get('TLS_BASE_URL', 'https://tls.kku.ac.kr'), stored_only=True)
    except RuntimeError as error:
        report = {
            'measurement': 'live TLS, controlled one-course fingerprint mismatch',
            'status': 'NOT_MEASURED',
            'reason': str(error),
            'requests': 0,
            'response_body_bytes': 0,
            'elapsed_seconds': 0,
            'notes': ['Stored-only authentication stopped before network login; no live comparison was run.'],
        }
        # Never overwrite the last successful live measurement with an unavailable run.
        output = REPO / 'tls-optimization-results/live-attempt.json'
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        # A report explaining that no measurement was possible must never be
        # treated as a successful benchmark by CI or a release script.
        return 2
    source = Path(os.environ.get('UNIVERSITY_AGENT_DB', Path.home() / '.university-agent' / 'university.db'))
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory(prefix='turtleneck-live-measure-') as directory:
        folder = Path(directory)
        with zipfile.ZipFile(REPO / 'tls-optimization-results/baseline_sources.zip') as archive:
            for name in ('moodle_provider.py', 'sync_tls.py'):
                (folder / name).write_bytes(archive.read(name))
        before = load_baseline(folder)['sync_tls']
        seed = folder / 'seed.db'
        with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True)) as original, \
             closing(sqlite3.connect(seed)) as target:
            original.backup(target)
        setup_metrics = RequestMetrics()
        setup_session = session.fork()
        setup_session.metrics = setup_metrics
        setup_session._build_opener()
        provider = MoodleTLSProvider(setup_session)
        preflight = provider.preflight(username)
        if not preflight['courseIds']:
            raise RuntimeError('No courses available for measurement')
        selected = preflight['courseIds'][0]
        forced = dict(preflight['fingerprints'])
        forced[selected] = 'controlled-refresh-required'
        # Keep every other scope fresh so the comparison really exercises one
        # changed course instead of accidentally including a TTL refresh.
        fresh_stamp = sync_policy.now().isoformat()
        fresh_checks = json.dumps({course_id: fresh_stamp for course_id in preflight['courseIds']})
        # Same starting state for both runs; no actual TLS course is modified.
        with closing(LocalDatabase(seed)) as database:
            database.save_sync_state(username, {
                'course_ids': json.dumps(preflight['courseIds']),
                'course_fingerprints': json.dumps(forced),
                'resource_response_version': MoodleTLSProvider.RESOURCE_RESPONSE_VERSION,
                'sync_scope': sync_policy.scope_key(
                    os.environ.get('TLS_BASE_URL', 'https://tls.kku.ac.kr'), username),
                'academic_course_checks': fresh_checks,
                'notice_course_checks': fresh_checks,
                'resource_course_checks': fresh_checks,
                'file_course_checks': fresh_checks,
            })
        report = {
            'measurement': 'live TLS, controlled one-course fingerprint mismatch',
            'metadata_only': True, 'courses': len(preflight['courseIds']),
            'intended_changed_courses': 1,
            'authentication_setup': {'not_measured': True}, 'preflight_setup': setup_metrics.snapshot(),
            'notes': ['Both runs start from the same private DB backup and use the same authenticated account.',
                      'Only a local fingerprint is altered to force one course refresh. TLS is not modified.',
                      'Authentication is intentionally excluded from compared sync measurements.',
                      'Only aggregate counters are saved. Response bodies, URLs, course IDs and credentials are not saved.',
                      'No raw original file bytes are downloaded; metadata/viewer/status requests may still occur.',
                      'Two live runs are sequential; changing server content and network conditions affect byte/time comparisons.',
                      'Records from courses no longer present in the current enrollment are excluded from preservation comparison.'],
        }
        data = {}
        seed_data = None

        stable_courses = [dict(course) for course in provider._courses or []]
        stable_pages = provider._course_pages.copy()
        stable_preflight = {'courseIds': list(preflight['courseIds']),
                            'fingerprints': dict(preflight['fingerprints'])}

        def fixed_preflight(instance, _user_id):
            # Keep the one-course change controlled; a live page can change
            # between setup and either compared run.
            instance._courses = [dict(course) for course in stable_courses]
            instance._course_pages = stable_pages.copy()
            return dict(stable_preflight)

        for label, module in (('before', before), ('after', sync_tls)):
            path = folder / 'case.db'
            shutil.copyfile(seed, path)
            metrics = RequestMetrics()
            child = session.fork()
            child.metrics = metrics
            child._build_opener()
            with patch.object(sys, 'argv', ['sync_tls.py', '--ensure', '--metadata-only']), \
                 patch.dict(os.environ, {'UNIVERSITY_AGENT_DB': str(path), 'UNIVERSITY_AGENT_USER_ID': username}), \
                 patch.object(module, '_login_with_retries', return_value=(username, child)), \
                 patch.object(module.MoodleTLSProvider, 'preflight', fixed_preflight), \
                 redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                module.main()
            report[label] = metrics.snapshot()
            # Only equality flags and counts leave this private temporary directory.
            with closing(LocalDatabase(path, read_only=True)) as database:
                data[label] = {kind: getattr(database, 'get_' + kind)(username)
                               for kind in ('assignments', 'lectures', 'notices', 'resources', 'activities')}
            if label == 'after':
                with closing(LocalDatabase(seed, read_only=True)) as database:
                    seed_data = {kind: getattr(database, 'get_' + kind)(username) for kind in data[label]}
        current_course_ids = set(preflight['courseIds'])

        def normalized(rows, selected_only):
            return sorted([{key: value for key, value in row.items()
                            if key not in ('updatedAt', 'updated_at', 'downloadedAt', 'lastSyncedAt')}
                           for row in rows
                           if row.get('courseId') in current_course_ids
                           and (row.get('courseId') == selected) == selected_only],
                          key=lambda row: row['id'])
        report['selected_course_results_equal'] = {
            kind: normalized(data['before'][kind], True) == normalized(data['after'][kind], True)
            for kind in data['before']}
        stable_kinds = ('notices', 'resources', 'activities')
        report['unselected_records_preserved'] = {
            kind: normalized(seed_data[kind], False) == normalized(data['after'][kind], False)
            for kind in stable_kinds}
        report['academic_statuses_may_change'] = {
            kind: normalized(seed_data[kind], False) != normalized(data['after'][kind], False)
            for kind in ('assignments', 'lectures')}
        report['unselected_course_scope'] = {
            'compared_course_count': len(current_course_ids - {selected}),
            'excluded_local_course_records': True,
            'note': '로컬에만 남은 자율강좌·탈락 과목 기록은 수강 목록 정리 대상으로 비교에서 제외했다.',
        }
        report['selected_course_record_counts'] = {
            kind: sum(row.get('courseId') == selected for row in rows) for kind, rows in data['after'].items()}
    if not all(report['selected_course_results_equal'].values()) or not all(report['unselected_records_preserved'].values()):
        report.update({
            'status': 'NOT_MEASURED',
            'reason': '실시간 응답이 일관되지 않아 측정값을 저장하지 않았어요.',
            'inconsistent_selected_kinds': [
                kind for kind, equal in report['selected_course_results_equal'].items() if not equal
            ],
            'unpreserved_unselected_kinds': [
                kind for kind, equal in report['unselected_records_preserved'].items() if not equal
            ],
            'requests': 0,
            'response_body_bytes': 0,
            'elapsed_seconds': 0,
        })
        (REPO / 'tls-optimization-results/live-attempt.json').write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    report['source_db_bytes_unchanged'] = hashlib.sha256(source.read_bytes()).hexdigest() == original_hash
    report['status'] = 'MEASURED'
    for key in ('requests', 'response_body_bytes', 'elapsed_seconds'):
        report[key + '_reduction_percent'] = round((1 - report['after'][key] / report['before'][key]) * 100, 2)
    output = REPO / 'tls-optimization-results/live.json'
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, TimeoutError, ConnectionError, RuntimeError) as error:
        # A slow school response is a measurement failure, not a reason to
        # replace the last successful aggregate with partial counters.
        report = {
            'measurement': 'live TLS, controlled one-course fingerprint mismatch',
            'status': 'NOT_MEASURED',
            'reason': str(error) or '학교 서버 응답이 시간 제한을 넘겨 측정을 완료하지 못했어요.',
            'error_type': type(error).__name__,
            'requests': 0,
            'response_body_bytes': 0,
            'elapsed_seconds': 0,
            'notes': ['The last successful live.json was preserved; this file records only the failed attempt.'],
        }
        output = REPO / 'tls-optimization-results/live-attempt.json'
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
        raise SystemExit(2)
