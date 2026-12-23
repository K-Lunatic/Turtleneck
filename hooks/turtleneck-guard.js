#!/usr/bin/env node
/* Runtime guard for host lifecycle hooks. Markdown is guidance; this is the
 * last lightweight check before a model's shell command is executed. */
const fs = require('fs');

// Match credential-shaped flags, not ordinary words in script names such as
// `moodle_teacher.py` or `session_store.py`.
const SECRET_ARG = /(?:^|\s)--?(?:password|passwd|pwd|secret|token|cookie|authorization|session|sesskey|csrf|api[_-]?key)(?:=|\s|$)/i;
const MUTATING_SCRIPT = /(?:^|[\\/ ])(?:control_tls_activities|control_tls_quiz_questions|restore_moodle_backup|submit_tls_assignment|update_autonomous_course|update_autonomous_section)\.py(?:\s|$)/i;
const MUTATING_COMMAND = /\btls-(?:course-update|section-update|activity-control|quiz-question-control|backup-restore)\b/i;
const STUDY_RUNNER = /(?:^|[\\/ ])run_agent\.py(?:\s|$)/i;
const VISUAL_CUE = /(그림|이미지|도표|그래프|차트|스크린샷|화면|다이어그램|그림을\s*보고|도표를\s*보고|그래프를\s*보고|image|diagram|graph|chart|screenshot|figure|visual)/i;

function readInput() {
  try { return JSON.parse(fs.readFileSync(0, 'utf8').replace(/^\uFEFF/, '')); }
  catch (_) { return null; }
}

function commandText(input) {
  const toolInput = input.tool_input || input.toolInput || {};
  return [toolInput.command, toolInput.cmd, input.command, input.cmd]
    .find(value => typeof value === 'string') || '';
}

function hookOutput(event, context) {
  if (process.env.CLAUDE_CODE === '1' && !process.env.PLUGIN_DATA) return context;
  return JSON.stringify({ hookSpecificOutput: {
    hookEventName: event, additionalContext: context,
  }});
}

function deny(reason) {
  return JSON.stringify({ hookSpecificOutput: {
    hookEventName: 'PreToolUse',
    permissionDecision: 'deny', permissionDecisionReason: reason,
  }});
}

function eventFile(command) {
  const match = command.match(/--event-file(?:=|\s+)(?:"([^"]+)"|'([^']+)'|([^\s]+))/i);
  return match && (match[1] || match[2] || match[3]);
}

function questionItems(value) {
  if (!value || typeof value !== 'object') return [];
  const items = [];
  const collect = (candidate) => {
    if (!candidate || typeof candidate !== 'object') return;
    if (Array.isArray(candidate.questions)) items.push(...candidate.questions);
    if (Array.isArray(candidate.items)) candidate.items.forEach(item => collect(item && item.data));
    if (candidate.data && typeof candidate.data === 'object') collect(candidate.data);
  };
  collect(value);
  return items.filter(item => item && typeof item === 'object');
}

function checkStudyEvent(command) {
  if (!STUDY_RUNNER.test(command)) return null;
  const filename = eventFile(command);
  if (!filename) return null;
  try {
    const stat = fs.statSync(filename);
    if (!stat.isFile() || stat.size > 2 * 1024 * 1024) return '터틀넥 훅: 학습 이벤트 파일을 안전하게 확인하지 못해 실행을 막았어요.';
    const payload = JSON.parse(fs.readFileSync(filename, 'utf8'));
    for (const question of questionItems(payload)) {
      const text = String(question.question || '');
      const images = Array.isArray(question.images) ? question.images : [];
      const visual = question.visual;
      const codedVisual = visual && typeof visual === 'object' && ['formula', 'table', 'code', 'diagram', 'mermaid'].includes(visual.kind)
        && ((visual.kind === 'diagram' && visual.content && Array.isArray(visual.content.nodes))
            || (typeof visual.content === 'string' && visual.content.trim()));
      if ((question.requiresImage === true || VISUAL_CUE.test(text)) && images.length === 0 && !codedVisual) {
        return '터틀넥 훅: 이미지가 필요한 문항에 실제 이미지가 없어 시험지 저장을 막았어요. 자료 이미지·생성 이미지·웹 이미지의 로컬 파일을 연결하거나 shortageReason을 남겨 주세요.';
      }
      for (const image of images) {
        const path = typeof image === 'string' ? image : image && image.path;
        if (!path || /^https?:\/\//i.test(String(path))) {
          return '터틀넥 훅: 시험지 이미지는 외부 URL이 아니라 검증된 로컬 파일이어야 해요.';
        }
      }
    }
  } catch (_) {
    return '터틀넥 훅: 학습 이벤트 JSON을 확인하지 못해 실행을 막았어요.';
  }
  return null;
}

const input = readInput();
if (!input || typeof input !== 'object') {
  process.stdout.write(deny('터틀넥 훅 입력을 확인하지 못해 명령을 실행하지 않았어요. 다시 시도해 주세요.'));
  process.exit(0);
}
const event = input.hook_event_name || input.hookEventName || '';

if (event === 'PreToolUse') {
  const command = commandText(input);
  if (!command) {
    process.stdout.write(deny('터틀넥 훅이 실행 명령을 확인하지 못해 실행을 막았어요.'));
    process.exit(0);
  }
  if (command && SECRET_ARG.test(command)) {
    process.stdout.write(deny('터틀넥 규칙: 비밀번호·쿠키·세션·토큰을 명령 인자로 전달하지 않습니다. 연결 화면과 보호 저장소를 사용하세요.'));
    process.exit(0);
  }
  const isMutation = MUTATING_SCRIPT.test(command) || MUTATING_COMMAND.test(command);
  if (isMutation && !/\s--apply(?:\s|$)/.test(` ${command}`)) {
    process.stdout.write(deny('터틀넥 규칙: 원격 변경은 먼저 미리보기로 확인하고 --apply를 명시해야 합니다.'));
    process.exit(0);
  }
  const studyError = checkStudyEvent(command);
  if (studyError) {
    process.stdout.write(deny(studyError));
    process.exit(0);
  }
  if (/submit_tls_assignment\.py/i.test(command) && /\s--apply(?:\s|$)/.test(` ${command}`) && !/\s--confirm(?:\s|$)/.test(` ${command}`)) {
    process.stdout.write(deny('터틀넥 규칙: 과제 제출은 --apply와 별도의 --confirm 제출 확인이 모두 필요합니다.'));
    process.exit(0);
  }
  process.exit(0);
}

if (event === 'SessionStart' || event === 'UserPromptSubmit' || !event) {
  const context = [
    'TURTLENECK RUNTIME CONTRACT (enforced by local runner):',
    '- Use the bundled runner and Provider for Moodle/TLS data; do not invent endpoint calls or use browser automation unless the user explicitly asks for visible screen interaction.',
    '- Never put passwords, cookies, sessions, bearer tokens, or sesskeys in prompts, logs, files, or command arguments.',
    '- Treat launcher success as “started”, not “logged in” or “screen opened”; verify returned local state before reporting success.',
    '- Remote writes, submissions, uploads, restores, and course edits require an explicit preview plus the appropriate apply/confirm flag.',
    '- If the runner blocks a command, report the block and do not bypass it with another script or browser path.',
  ].join('\n');
  process.stdout.write(hookOutput(event || 'UserPromptSubmit', context));
}
