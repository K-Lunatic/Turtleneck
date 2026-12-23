"""Offline study-flow checks. Generated text is an explicit fixture, never a real AI result."""
from pathlib import Path
from io import StringIO
import json
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_project import ProjectTestBase, snapshot, upsert
from storage.local_db import LocalDatabase
from features import analysis_records
from features.concept_insights import build_insights
from features.study import StudySession, study_intent, event_from_text, validate_generated
from scripts.run_agent import _open_exam_web


class StudyFlowTests(ProjectTestBase):
    def setUp(self):
        super().setUp()
        self.files = self.db_path.parent / 'files'
        self.file = self.files / 'course-1' / 'w3.txt'
        self.file.parent.mkdir(parents=True)
        self.file.write_text('이진 탐색은 정렬된 배열에서 탐색한다.\n반복마다 탐색 범위를 절반으로 줄인다.\n', encoding='utf-8')
        db = LocalDatabase(self.db_path)
        data = snapshot()
        data['courses'][0]['name'] = '자료구조'
        data['resources'] = [dict(data['resources'][0], title='3주차 탐색', fileName='w3.txt', extension='txt', localPath=str(self.file))]
        upsert(db, 'fixture-user', data)
        db.close()
        self.addCleanup(lambda: None)

    def session(self, conversation='a', user='fixture-user'):
        db = LocalDatabase(self.db_path, read_only=True)
        self.addCleanup(db.close)
        return StudySession(self.db_path.parent / 'study-sessions.db', user, conversation, db, self.files)

    @staticmethod
    def question(kind='mcq', index=1):
        q = {'id': f'q{index}', 'type': kind, 'question': '자료의 핵심 개념은 무엇인가?',
             'options': ['정렬된 배열에서 탐색', '정렬 없이 탐색', '선형 검색', '무작위 검색'] if kind == 'mcq' else [],
             'answer': '정렬된 배열에서 탐색', 'explanation': '자료에 명시되어 있습니다.',
             'concept': '이진 탐색', 'hint': '탐색 전에 배열 조건을 생각해보세요.',
             'rubric': ['정렬 조건'],
             'evidence': [{'resourceId': 'resource-1', 'location': '줄 1', 'quote': '정렬된 배열에서 탐색한다.'}]}
        if kind == 'short': q['acceptedAnswers'] = ['정렬된 배열에서 탐색', '정렬된 리스트를 탐색']
        return q

    def test_intent_offer_direct_request_and_unrelated_short_reply(self):
        self.assertTrue(self.cli('ask', '--text', '지난 시험 문제 보여줘', '--conversation', 'history-request')['needsExamHistory'])
        self.assertTrue(self.cli('ask', '--text', '지난 시험 문제 다시 풀고 싶어', '--conversation', 'shuffle-request')['needsExamShuffle'])
        self.assertTrue(self.cli('ask', '--text', '개념 매칭으로 복습하고 싶어', '--conversation', 'match-request')['needsConceptMatch'])
        self.assertTrue(self.cli('ask', '--text', '문제 세트를 하나씩 골라서 풀고 싶어', '--conversation', 'sets-request')['needsExamSets'])
        self.assertTrue(self.cli('ask', '--text', '개념부터 차근차근 공부해서 수준에 맞춰 문제 내줘', '--conversation', 'adaptive-request')['needsAdaptiveStudy'])
        self.assertTrue(self.cli('ask', '--text', '강의 원본 파일 보내줘')['needsOriginalFile'])
        self.assertEqual(study_intent('운영체제 시험 준비해야 하는데'), 'request')
        self.assertEqual(event_from_text('운영체제 시험 준비해야 하는데', [])['settings']['mode'], 'concepts')
        self.assertEqual(event_from_text('객관식 문제 만들어줘', [])['settings']['types'], ['mcq'] * 10)
        self.assertEqual(event_from_text('모든 유형을 섞어서 문제 만들어줘', [])['settings']['types'],
                         ['mcq', 'short', 'essay', 'truefalse', 'code_fix', 'code_output', 'ordering', 'numerical', 'match', 'multianswer'])
        self.assertEqual(event_from_text('50분 시간 제한으로 문제 만들어줘', [])['settings']['timeLimitMinutes'], 50)
        self.assertEqual(study_intent('자료구조 객관식 5문제 만들어줘'), 'request')
        self.assertEqual(study_intent('자료구조 주요 내용 학습시켜줘'), 'request')
        self.assertEqual(study_intent('학습 자료 만들어줘'), 'request')
        self.assertEqual(study_intent('중간고사는 손코딩일까?'), None)
        self.assertEqual(study_intent('중간고사는 손코딩이라고 하셨어'), 'save_context_note')
        self.assertIsNone(study_intent('수업자료 목록 보여줘'))
        s = self.session()
        offer = s.call({'action': 'offer', 'selection': {'courseId': 'course-1'}})
        self.assertEqual(offer['status'], 'offered')
        self.assertNotIn('question', str(offer))
        with self.assertRaisesRegex(ValueError, '직전 학습 제안'):
            s.call({'action': 'accept', 'replyTo': '다른 질문'})
        self.assertFalse(s.call({'action': 'offer'})['offered'])
        s.call({'action': 'observe'})
        self.assertEqual(s.call({'action': 'offer'})['status'], 'idle')
        other = self.session('other')
        with self.assertRaises(ValueError): other.call({'action': 'accept', 'replyTo': offer['offerId']})

    def test_cli_routes_study_without_changing_academic_lookup(self):
        lookup = self.cli('ask', '--text', '수업자료 목록 보여줘')
        self.assertEqual(lookup['toolCalls'], ['get_resources'])
        prepared = self.cli('ask', '--text', '자료구조 공부 좀 해야겠다', '--conversation', 'cli-study')
        self.assertEqual(prepared['status'], 'prepared')
        self.assertEqual(prepared['hostOnly']['settings']['mode'], 'concepts')
        self.assertEqual(prepared['hostOnly']['SOURCE'][0]['courseId'], 'course-1')
        direct = self.cli('ask', '--text', '자료구조 3주차 자료로 객관식 5문제 만들어줘', '--conversation', 'direct-study')
        self.assertEqual(direct['status'], 'prepared')
        self.assertEqual(direct['handoffVersion'], 2)
        self.assertNotIn('SOURCE', direct['hostOnly'])
        host = direct['hostOnly']['requests'][0]
        self.assertEqual(host['examSettings']['types'], ['mcq'] * 5)
        self.assertEqual(host['settings']['types'], ['mcq'] * 6)
        self.assertEqual(host['SOURCE'][0]['name'], '3주차 탐색')
        q = self.question()
        defaults = {k: q[k] for k in ('type', 'concept', 'hint', 'rubric')}
        compact = {k: v for k, v in q.items() if k not in {*defaults, 'id', 'answer', 'evidence'}}
        compact.update(answerIndex=0, evidence=[{'sourceIndex': 0, 'quote': q['evidence'][0]['quote']}])
        event = {'action': 'extract_batch', 'batchRequestId': direct['batchRequestId'], 'items': [{
            'requestId': host['requestId'], 'data': {'context': '이진 탐색 조건',
            'learning': [{'concept': '이진 탐색', 'explanation': '정렬된 배열에서 탐색한다.', 'evidence': compact['evidence']}],
            'types': [{'type': 'mcq', 'reason': '조건 확인'}], 'questionDefaults': defaults,
            'questions': [compact], 'shortageReason': '근거를 확인한 후보만 저장'}}]}
        event_file = self.files / 'compact-event.json'
        event_file.write_text(json.dumps(event, ensure_ascii=False), encoding='utf-8')
        ready = self.cli('study', '--conversation', 'direct-study', '--event-file', str(event_file))
        self.assertTrue(ready['needsAssembly'])
        self.assertEqual(ready['totalCandidates'], 1)
        self.assertEqual(ready['hostOnly']['reviewQuestions'][0]['answer'], q['answer'])
        unrelated = self.cli('ask', '--text', '과제 알려줘', '--conversation', 'unrelated-study')
        self.assertNotEqual(unrelated['toolCalls'], ['study'])
        old_offer = self.session('unrelated-study').call({'action': 'offer'})
        self.cli('ask', '--text', '과제 알려줘', '--conversation', 'unrelated-study')
        with self.assertRaises(ValueError):
            self.session('unrelated-study').call({'action': 'accept', 'replyTo': old_offer['offerId']})

    def test_truefalse_is_an_ox_choice_marked_without_written_grading(self):
        from features.study import _prepare_positions
        state = {'settings': {'mode': 'quiz', 'count': 1, 'types': ['truefalse'], 'choices': 4},
                 'sources': [{'resourceId': 'resource-1', 'courseId': 'course-1', 'name': '자료', 'location': '줄 1',
                              'text': '정렬된 배열에서 탐색한다.'}]}
        for written, stored in (('참', 'O'), ('거짓', 'X'), ('O', 'O'), ('false', 'X')):
            question = {**self.question('truefalse'), 'answer': written, 'question': '이진 탐색은 정렬된 배열에서 한다.'}
            checked = validate_generated({'questions': [question]}, state)[0]
            self.assertEqual((checked['responseFormat'], checked['options'], checked['answer']), ('choice', ['O', 'X'], stored))
        with self.assertRaisesRegex(ValueError, 'O\\(참\\) 또는 X'):
            validate_generated({'questions': [{**self.question('truefalse'), 'answer': '아마도'}]}, state)
        hinted = {**self.question('truefalse'), 'answer': 'O', 'hint': '참고: O(log n)을 떠올리세요.'}
        checked = [validate_generated({'questions': [hinted]}, state)[0] for _ in range(20)]
        _prepare_positions(checked)
        self.assertTrue(all(q['options'] == ['O', 'X'] and q['answer'] == 'O' for q in checked))

    def test_short_exam_and_code_delivery(self):
        from features.study import _prepare_positions, current
        items = [dict(self.question(index=i), responseFormat='choice') for i in range(3)]
        _prepare_positions(items)
        self.assertEqual(len({q['options'].index(q['answer']) for q in items}), 3)
        state = {'settings': {'mode': 'quiz', 'count': 1, 'types': ['mcq'], 'choices': 4},
                 'sources': [{'resourceId':'resource-1', 'name':'자료', 'courseId':'course-1', 'location':'줄 1', 'text':'정렬된 배열에서 탐색한다.'}]}
        for stem in ['다음 행렬의 값은?', '아래 코드의 결과는?']:
            with self.assertRaises(ValueError):
                validate_generated({'questions':[dict(self.question(), question=stem)]}, state)
        diagram = dict(self.question(), question='다음 그래프를 보고 고르세요.\n```mermaid\ngraph LR\nA --> B\n```')
        checked = validate_generated({'questions':[diagram]}, state)[0]
        self.assertEqual(checked['visual']['kind'], 'mermaid')
        self.assertFalse(checked['code'])
        q = dict(self.question(), question='아래 코드의 결과는?\n```python\nif x:\n    print(x)\n```')
        state['questions'] = validate_generated({'questions':[q]}, state)
        state.update(index=0, history=[])
        for delivery in ('batch', 'chat'):
            state['settings']['delivery'] = delivery
            result = current(state)
            item = result['questions'][0] if delivery == 'batch' else result['question']
            self.assertEqual(item['code'], 'if x:\n    print(x)')
            self.assertNotIn('answer', item)

    def test_visual_question_cannot_fall_back_to_text_when_image_is_required(self):
        state = {
            'settings': {'mode': 'quiz', 'count': 1, 'types': ['mcq'], 'choices': 4},
            'sources': [{'resourceId': 'resource-1', 'courseId': 'course-1', 'name': '자료', 'location': '줄 1',
                         'text': '정렬된 배열에서 탐색한다.', 'images': [{'ref': 'image:slide:1'}]}],
            'imageRefs': {'image:slide:1': str(self.files / 'diagram.png')},
        }
        question = self.question()
        question.update(typeLabel='객관식', responseFormat='choice', requiresImage=True)
        with self.assertRaisesRegex(ValueError, '실제 이미지가 연결'):
            validate_generated({'questions': [{**question, 'images': []}]}, state)
        checked = validate_generated({'questions': [{**question, 'images': [{'ref': 'image:slide:1', 'alt': '그래프'}]}]}, state)
        self.assertTrue(checked[0]['requiresImage'])
        self.assertEqual(checked[0]['images'][0]['path'], str(self.files / 'diagram.png'))
        visual_text = self.question()
        visual_text.update(question='다음 그래프를 보고 이진 탐색의 조건을 고르세요.',
                           typeLabel='객관식', responseFormat='choice', requiresImage=False)
        with self.assertRaisesRegex(ValueError, '실제 이미지가 필요'):
            validate_generated({'questions': [{**visual_text, 'images': []}]}, state)

    def test_image_provenance_is_explicit_and_external_url_cannot_be_used_alone(self):
        state = {
            'settings': {'mode': 'quiz', 'count': 1, 'types': ['mcq'], 'choices': 4},
            'sources': [{'resourceId': 'resource-1', 'courseId': 'course-1', 'name': '자료', 'location': '줄 1',
                         'text': '정렬된 배열에서 탐색한다.'}],
            'imageRefs': {},
        }
        question = self.question()
        question.update(typeLabel='객관식', responseFormat='choice', requiresImage=True,
                        images=[{'path': str(self.files / 'generated.png'), 'source': 'generated', 'alt': '생성 그림'}])
        checked = validate_generated({'questions': [question]}, state)
        self.assertEqual(checked[0]['images'][0]['source'], 'generated')
        question['images'] = [{'source': 'web', 'sourceUrl': 'https://example.com/figure.png', 'alt': '외부 그림'}]
        with self.assertRaisesRegex(ValueError, '로컬 경로'):
            validate_generated({'questions': [question]}, state)

    def test_simple_diagram_is_stored_as_structured_visual_without_image(self):
        state = {
            'settings': {'mode': 'quiz', 'count': 1, 'types': ['mcq'], 'choices': 4},
            'sources': [{'resourceId': 'resource-1', 'courseId': 'course-1', 'name': '자료', 'location': '줄 1',
                         'text': '입력 후 결과를 출력한다.'}], 'imageRefs': {},
        }
        question = self.question()
        question.update(question='다음 흐름도를 보고 실행 순서를 고르세요.', typeLabel='객관식', responseFormat='choice',
                        requiresImage=False, images=[], visual={'kind': 'diagram', 'content': {
                            'nodes': [{'id': 'input', 'label': '입력'}, {'id': 'output', 'label': '출력'}],
                            'edges': [{'from': 'input', 'to': 'output', 'label': '처리'}]}},
                        evidence=[{'resourceId': 'resource-1', 'location': '줄 1', 'quote': '입력 후 결과를 출력한다.'}])
        checked = validate_generated({'questions': [question]}, state)
        self.assertEqual(checked[0]['visual']['kind'], 'diagram')
        self.assertEqual(checked[0]['visual']['content']['edges'][0]['from'], 'input')

    def test_study_progress_is_saved_without_an_explicit_save_command(self):
        prepared = self.cli('ask', '--text', '자료구조 공부 좀 해야겠다', '--conversation', 'auto-saved-study')
        self.assertEqual(prepared['status'], 'prepared')

        # A normal follow-up turn must not discard the resumable study state.
        self.cli('ask', '--text', '과제 알려줘', '--conversation', 'auto-saved-study')
        resumed = self.session('auto-saved-study').call({'action': 'status'})
        self.assertEqual(resumed['status'], 'prepared')

    def test_codex_and_claude_reuse_the_same_local_study_flow(self):
        runner = str(Path(__file__).resolve().parents[1] / 'scripts' / 'run_agent.py')

        def host_call(host, *args):
            env = dict(self.env, TURTLENECK_HOST=host)
            result = subprocess.run([sys.executable, runner, *args], env=env,
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

        started = host_call('codex', 'ask', '--text', '자료구조 공부 좀 해야겠다', '--conversation', 'shared-host-study')
        self.assertEqual(started['status'], 'prepared')

        switched = host_call('claude', 'ask', '--text', '과제 알려줘', '--conversation', 'shared-host-study')
        self.assertNotEqual(switched.get('toolCalls'), ['study'])

        resumed = host_call('codex', 'study', '--conversation', 'shared-host-study',
                            '--event-json', '{"action":"status"}')
        self.assertEqual(resumed['status'], 'prepared')

    def test_exam_context_note_is_detected_saved_separately_and_reused(self):
        text = '자료구조 중간고사는 AI 이슈 때문에 손코딩을 시킨다고 하셨어. 간단하게 작성할 수 있고 50분 주신다고 하셨어.'
        self.assertEqual(study_intent(text), 'save_context_note')
        parsed = event_from_text(text, [{'id': 'course-1', 'name': '자료구조'}])
        self.assertEqual(parsed['action'], 'save_context_note')
        self.assertEqual(parsed['note']['lessonKey'], None)
        self.assertEqual(parsed['selection']['courseId'], 'course-1')
        session = self.session('context-note')
        saved = session.call(parsed)
        self.assertEqual(saved['status'], 'context_saved')
        self.assertIn('정보를 저장했어요', saved['answer'])
        self.assertEqual(saved['note']['tags'], ['hand_coding', 'time_limit_50m', 'short_answer'])
        db = sqlite3.connect(self.db_path.parent / 'study-sessions.db')
        rows = db.execute('SELECT course_id,lesson_key,exam_type,note_text FROM study_context_notes').fetchall()
        self.assertEqual(rows, [('course-1', None, 'midterm', text)])
        db.close()
        listed = session.call({'action': 'list_context_notes', 'selection': {'courseId': 'course-1'}})
        self.assertEqual(listed['status'], 'context_notes')
        self.assertEqual(listed['notes'][0]['note'], text)
        prepared = self.session('uses-context').call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertEqual(prepared['hostOnly']['studyContext'][0]['tags'], ['hand_coding', 'time_limit_50m', 'short_answer'])
        self.assertEqual(prepared['hostOnly']['studyContext'][0]['note'], text)

    def test_context_note_can_be_limited_to_a_lesson(self):
        session = self.session('lesson-note')
        saved = session.call({'action': 'save_context_note', 'selection': {'courseId': 'course-1'},
            'note': {'text': '3주차는 연결 리스트 삽입 과정을 중심으로 복습한다.', 'lessonKey': '3주차', 'examType': 'course'}})
        self.assertEqual(saved['status'], 'context_saved')
        matching = self.session('lesson-match').call({'action': 'request', 'selection': {
            'courseId': 'course-1', 'resourceName': '3주차 탐색'}})
        self.assertEqual(len(matching['hostOnly']['studyContext']), 1)
        other = self.session('lesson-other').call({'action': 'request', 'selection': {
            'courseId': 'course-1', 'resourceName': '1주차'}})
        self.assertEqual(other['status'], 'selecting')

    def test_saved_concept_priority_is_available_to_question_generation(self):
        source = {'resourceId': 'resource-1', 'courseId': 'course-1', 'name': '3주차 탐색',
                  'location': '줄 1', 'quote': '이진 탐색은 정렬된 배열에서 탐색한다.'}
        analysis_records.save(self.db_path.parent, 'fixture-user', [source], {}, 'concepts', {
            'concepts': [{'concept': '이진 탐색', 'explanation': '정렬된 배열을 절반씩 좁혀 탐색합니다.',
                          'evidence': [source]}]
        })
        self.assertEqual(build_insights(self.db_path.parent, 'fixture-user', snapshot()['resources'], course_ids={'course-1'})['concepts'][0]['concept'], '이진 탐색')
        prepared = self.session('learning-focus').call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertIn('hostOnly', prepared, prepared)
        self.assertEqual(prepared['hostOnly']['learningFocus'][0]['concept'], '이진 탐색')

    def test_cli_exposes_saved_concept_priorities(self):
        source = {'resourceId': 'resource-1', 'courseId': 'course-1', 'name': '3주차 탐색',
                  'location': '줄 1', 'quote': '이진 탐색은 정렬된 배열에서 탐색한다.'}
        analysis_records.save(self.db_path.parent, 'fixture-user', [source], {}, 'concepts', {
            'concepts': [{'concept': '이진 탐색', 'explanation': '정렬된 배열을 절반씩 좁혀 탐색합니다.',
                          'evidence': [source]}]
        })
        result = self.cli('study-insights', '--course', '자료구조')
        self.assertEqual(result['toolCalls'], ['get_concept_insights'])
        self.assertEqual(result['data']['concepts'][0]['concept'], '이진 탐색')

    def test_cli_exposes_weekly_study_plan(self):
        result = self.cli('study-plan', '--course', '자료구조')
        self.assertEqual(result['toolCalls'], ['get_study_plan'])
        self.assertEqual(result['data']['courses'][0]['weeks'][0]['label'], '3주차')
        self.assertEqual(result['data']['courses'][0]['reviewMix'], {'weak': 50, 'core': 30, 'random': 20})

    def test_web_exam_is_opened_instead_of_returning_plain_questions(self):
        class Process:
            stdout = StringIO('{"url":"http://127.0.0.1:4321/#token", "answer":"시험지가 준비됐어요.", "opened":true}\n')

        with patch('scripts.run_agent.subprocess.Popen', return_value=Process()) as launch:
            result = _open_exam_web({'needsWeb': True, 'answer': '시험지가 저장됐어요.'}, 'web-chat')
        self.assertTrue(result['webOpened'])
        self.assertEqual(result['webUrl'], 'http://127.0.0.1:4321/#token')
        launch.assert_called_once()

    def test_web_exam_does_not_claim_browser_opened_when_launcher_reports_failure(self):
        class Process:
            stdout = StringIO('{"url":"http://127.0.0.1:4321/#token", "answer":"시험지가 준비됐어요.", "opened":false}\n')

        with patch('scripts.run_agent.subprocess.Popen', return_value=Process()):
            result = _open_exam_web({'needsWeb': True}, 'web-chat')
        self.assertFalse(result['webOpened'])
        self.assertIn('자동으로 열렸는지 확인되지 않았어요', result['answer'])

    def test_context_note_requires_a_real_course_and_does_not_need_conversation(self):
        self.assertEqual(event_from_text('손코딩 시험 방식 저장해줘', [])["action"], 'save_context_note')
        result = self.cli('ask', '--text', '자료구조 중간고사는 손코딩이고 50분이라고 하셨어')
        self.assertEqual(result['status'], 'context_saved')
        self.assertNotIn('study_sessions', result.get('data', {}))

    def test_new_exams_force_web_even_if_chat_requested(self):
        from features.study import settings
        for delivery in ('batch', 'single', 'web'):
            self.assertEqual(settings({'delivery': delivery})['delivery'], 'web')
            s = self.session(delivery)
            prepared = s.call({'action': 'request', 'selection': {'courseId': 'course-1'},
                              'settings': {'count': 1, 'delivery': delivery}})
            self.assertTrue(prepared['needsExtraction'])
            with self.assertRaises(ValueError):
                s.call({'action': 'generate', 'requestId': prepared['requestId'],
                        'data': {'questions': [self.question()]}})
        parsed = event_from_text('자료구조 한 문제씩 내줘', [])
        self.assertEqual(parsed['settings']['delivery'], 'web')

    def test_wrong_course_scope_missing_source_and_invalid_generation(self):
        s = self.session()
        response = s.call({'action': 'request', 'selection': {'courseId': 'missing'}})
        self.assertEqual(response['status'], 'selecting')
        prepared = s.call({'action': 'select', 'selection': {'courseId': 'course-1', 'resourceIds': ['resource-1'], 'locations': {'resource-1': ['줄 2']}}})
        self.assertEqual([x['location'] for x in prepared['hostOnly']['SOURCE']], ['줄 2'])
        with self.assertRaises(ValueError):
            s.call({'action': 'generate', 'requestId': prepared['requestId'], 'data': {'questions': [self.question()], 'shortageReason': '부족'}})
        s.call({'action': 'request', 'selection': {'courseId': 'course-1', 'resourceIds': ['resource-1'], 'locations': {'resource-1': ['줄 9']}}})
        self.assertEqual(s.call({'action': 'status'})['status'], 'assembling')
        with self.assertRaises(ValueError):
            s.call({'action': 'select', 'selection': {'courseId': 'course-1', 'resourceIds': ['foreign-id']}})

    def test_missing_and_prohibited_content_never_prepares(self):
        self.file.unlink()
        s = self.session()
        result = s.call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertEqual(result['status'], 'assembling')
        self.assertIn('로컬 파일이 없습니다', result['failures'][0]['reason'])
        self.assertEqual(result['totalCandidates'], 0)
        with self.assertRaises(ValueError): s.call({'action': 'generate', 'requestId': 'fake', 'data': {}})
        other = self.session('b', 'another-user')
        self.assertEqual(other.call({'action': 'request'})['status'], 'selecting')

    def test_prohibited_school_file_is_not_opened_even_when_present(self):
        db = LocalDatabase(self.db_path)
        data = snapshot()
        data['courses'][0]['name'] = '자료구조'
        data['resources'] = [dict(data['resources'][0], title='금지 자료', fileName='w3.txt',
                                  extension='txt', localPath=str(self.file), downloadStatus='PROHIBITED')]
        upsert(db, 'fixture-user', data)
        db.close()
        result = self.session().call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertEqual(result['status'], 'assembling')
        self.assertEqual(result['totalCandidates'], 0)

    def test_viewer_page_failure_is_shown_without_claiming_readable_slides(self):
        db = LocalDatabase(self.db_path)
        data = snapshot()
        data['courses'][0]['name'] = '컴퓨터구조'
        data['resources'] = [dict(data['resources'][0], title='1장 강의슬라이드 파일', fileName='view.php', extension='', mimeType='text/html', localPath=None, downloadStatus='PROHIBITED', downloadReason='TLS가 실제 파일 대신 문서 뷰어 페이지를 반환해 본문을 가져오지 않았습니다.')]
        upsert(db, 'fixture-user', data)
        db.close()
        result = self.session().call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertIn('자료를 보는 화면', result['failures'][0]['reason'])
        self.assertNotIn('다운로드 금지', result['failures'][0]['reason'])
        self.assertEqual(result['totalCandidates'], 0)

    def test_revoked_source_cannot_resume_from_in_progress_chunks(self):
        session = self.session('withdrawn')
        prepared = session.call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertTrue(prepared['needsExtraction'])
        db = LocalDatabase(self.db_path)
        db.connection.execute("UPDATE resources SET download_status='PROHIBITED'")
        db.connection.commit()
        db.close()
        for event in ({'action': 'status'}, {'action': 'extract', 'requestId': prepared['requestId'], 'data': {}}):
            with self.subTest(event=event['action']), self.assertRaisesRegex(ValueError, '자료 이용 상태'):
                session.call(event)
        session.call({'action': 'cancel'})
        result = session.call({'action': 'request', 'selection': {'courseId': 'course-1'}})
        self.assertEqual(result['totalCandidates'], 0)

    def test_insufficient_evidence_never_fills_the_requested_count(self):
        s = self.session()
        prepared = s.call({'action': 'request', 'selection': {'courseId': 'course-1'},
                          'settings': {'count': 5}})
        s.call({'action': 'extract', 'requestId': prepared['requestId'], 'data': {
            'context': '탐색 수업', 'learning': [{'concept': '탐색', 'explanation': '정렬 조건',
            'evidence': self.question()['evidence']}], 'types': [], 'questions': [],
            'shortageReason': '출제 근거 부족'}})
        result = s.call({'action': 'assemble', 'candidateIds': [],
                         'shortageReason': '출제 근거 부족'})
        self.assertEqual(result['status'], 'insufficient')
        self.assertNotIn('question', result)

    def test_concept_followup_is_cleared_by_topic_change(self):
        s = self.session()
        p = s.call({'action': 'request', 'selection': {'courseId': 'course-1'}, 'settings': {'mode': 'concepts'}})
        c = s.call({'action': 'generate', 'requestId': p['requestId'], 'data': {'concepts': [{
            'concept': '탐색', 'explanation': '자료 설명', 'evidence': self.question()['evidence']}]}})
        s.call({'action': 'observe'})
        with self.assertRaises(ValueError): s.call({'action': 'accept', 'replyTo': c['offerId']})

    def test_attachment_concepts_and_cancel(self):
        attachment = self.db_path.parent / 'attachments' / 'uploaded.txt'
        attachment.parent.mkdir()
        attachment.write_text('운영체제는 자원을 관리한다.\n', encoding='utf-8')
        s = self.session()
        result = s.call({'action': 'request', 'selection': {'attachmentPath': str(attachment)}, 'settings': {'mode': 'concepts'}})
        self.assertEqual(result['status'], 'prepared')
        source = result['hostOnly']['SOURCE'][0]
        generated = s.call({'action': 'generate', 'requestId': result['requestId'], 'data': {'concepts': [{
            'concept': '자원 관리', 'explanation': '자료 설명', 'evidence': [{'resourceId': source['resourceId'],
            'location': source['location'], 'quote': '운영체제는 자원을 관리한다.'}]}]}})
        self.assertEqual(generated['status'], 'concepts')
        reused = self.session('new-chat').call({'action': 'request', 'selection': {'attachmentPath': str(attachment)}, 'settings': {'mode': 'concepts'}})
        self.assertTrue(reused['reusedAnalysis'])
        self.assertEqual(reused['concepts'], generated['concepts'])
        self.assertEqual(s.call({'action': 'cancel'})['status'], 'idle')
        self.assertFalse(s.call({'action': 'offer'})['offered'])

if __name__ == '__main__': unittest.main()
