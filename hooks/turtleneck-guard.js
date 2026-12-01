#!/usr/bin/env node
/* Runtime guard for host lifecycle hooks. Markdown is guidance; this is the
 * last lightweight check before a model's shell command is executed. */
const fs = require('fs');

// Match credential-shaped flags, not ordinary words in script names such as
// `moodle_teacher.py` or `session_store.py`.
const SECRET_ARG = /(?:^|\s)--?(?:password|passwd|pwd|secret|token|cookie|authorization|session|sesskey|csrf|api[_-]?key)(?:=|\s|$)/i;
const MUTATING_SCRIPT = /(?:^|[\\/ ])(?:control_tls_activities|control_tls_quiz_questions|restore_moodle_backup|submit_tls_assignment|update_autonomous_course|update_autonomous_section)\.py(?:\s|$)/i;
const MUTATING_COMMAND = /\btls-(?:course-update|section-update|activity-control|quiz-question-control|backup-restore)\b/i;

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
