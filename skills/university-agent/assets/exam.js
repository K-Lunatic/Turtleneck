'use strict';
const $ = id => document.getElementById(id);
const API_ROOT = document.documentElement.dataset.apiRoot || '';
const APP_ROOT = document.documentElement.dataset.appRoot || '/';
const fragment = location.hash.slice(1);
let savedToken = '';
try { savedToken = sessionStorage.getItem('exam-token') || ''; } catch (_) { /* Browser privacy settings can disable storage. */ }
const token = /^[A-Za-z0-9_-]{43}$/.test(fragment) ? fragment : savedToken;
// Tab-scoped token survives refresh, but never enters a request URL or localStorage.
try {
  sessionStorage.setItem('exam-token', token);
  history.replaceState(null, '', APP_ROOT);
} catch (_) { /* Keep the fragment for refresh when tab storage is unavailable. */ }
const SVG = 'http://www.w3.org/2000/svg';
const OUTCOME = {correct: '맞았어요', partial: '일부만 맞았어요', incorrect: '틀렸어요', pending: '채점 대기 중'};
const STATE = {correct: '맞았어요', partial: '일부 맞음', incorrect: '틀렸어요', pending: '채점 중'};
// Each source file keeps one band colour across labels, rail rows and evidence, like a shelf's colour sticker.
let sourceOrder = [];
const band = name => 'band-' + (Math.max(0, sourceOrder.indexOf(name)) % 5 + 1);
let exam, drafts = {}, revision = 0, timer, clockTimer, clockBaseElapsed = null, clockSyncedAt = 0, focusRequest = Promise.resolve(), focusedQuestionId = '', saving = Promise.resolve(), submitting = false, dirty = false, editVersion = 0, starting = false;
function node(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}
function error(message) { $('error').textContent = message; $('error').hidden = !message; }
async function api(path, data) {
  let response;
  try {
    response = await fetch(API_ROOT + path, {method: data ? 'POST' : 'GET', headers: {'X-Exam-Token': token, 'Content-Type': 'application/json'}, body: data ? JSON.stringify(data) : undefined});
  } catch (_) {
    // The local exam server stopped (paused window, app restart): typing stays in this tab.
    throw new Error('시험 연결이 잠시 끊겼어요. 입력한 답안은 이 창에 보관돼 있어요.');
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || '시험 연결을 확인하고 있어요. 잠시 후 다시 시도해 주세요.');
  return result;
}
// Turtleneck refuses a request when the exam it names is no longer its conversation's current one, the answers
// moved on in another window, the exam was already submitted or not yet started. None of these is the student's
// problem: the page reloads the exam Turtleneck is on and carries on, instead of asking for a refresh.
const STALE = ['시험지가 바뀌었', '이미 제출했거나', '다른 시험 창', '시험 시작 버튼을 먼저', '지금 기록할 수 있는', '지금 표시를 남길 수 있는', '읽기 전용', '새 시험지'];
const isStale = e => STALE.some(text => String(e?.message || '').includes(text));
// Redraw from the server; answers typed here for the same exam and not yet saved are put back and saved again.
async function resync() {
  const data = await api('/api/exam');
  const keep = data.examId === exam?.examId && dirty ? {...drafts} : null;
  render(data); error('');
  if (keep && data.status === 'question' && data.webStarted !== false) {
    const checked = new Set((data.feedback || []).map(item => item.questionId));
    Object.entries(keep).forEach(([id, value]) => { if (!checked.has(id) && id in drafts) { drafts[id] = value; exam.drafts[id] = value; } });
    render(exam); editVersion++; dirty = true; backup();
    await saveDraft(true);
  }
  return data;
}
// Unsaved answers are mirrored in this tab, so a refresh, a stopped local server or a conflict never loses typing.
const backupKey = () => 'exam-draft:' + exam.examId;
function backup() { try { sessionStorage.setItem(backupKey(), JSON.stringify(drafts)); } catch (_) { /* Storage blocked: the save line still says what is unsaved. */ } }
function clearBackup() { try { sessionStorage.removeItem(backupKey()); } catch (_) {} }
function restoreBackup() {
  if (exam.readOnly || exam.status !== 'question' || exam.webStarted === false) return;
  let saved = null;
  try { saved = JSON.parse(sessionStorage.getItem(backupKey()) || 'null'); } catch (_) { return; }
  if (!saved || typeof saved !== 'object') return;
  const checked = new Set((exam.feedback || []).map(item => item.questionId));
  const changed = exam.questions.filter(q => !checked.has(q.id) && typeof saved[q.id] === 'string' && saved[q.id] !== (exam.drafts[q.id] || ''));
  if (!changed.length) { clearBackup(); return; }
  changed.forEach(q => { exam.drafts[q.id] = saved[q.id]; });
  render(exam); editVersion++; dirty = true;
  $('saved').textContent = '저장되지 않았던 답안 ' + changed.length + '개를 이 창에서 되살렸어요';
  // Keep the count visible after the save line updates, so the restore is not missed.
  saveDraft().then(() => { if (!dirty) $('saved').textContent = '되살린 답안 ' + changed.length + '개까지 저장했어요'; }, () => {});
}
// Server wording for a stale revision (study.py draft check). The answers typed in this window are the newest,
// so they win: take the current revision and save them again, without asking.
const isConflict = e => String(e?.message || '').startsWith('다른 시험 창');
function questionError(q, message) { const box = $('q-error-' + q.id); if (box) { box.textContent = message; box.hidden = !message; } }
// Call-number style label: source name on top, exact location under it.
function sourceLabel(sources, className) {
  if (!Array.isArray(sources) || !sources.length) return null;
  const first = sources[0], label = node('span', undefined, 'label ' + band(first.name) + (className ? ' ' + className : ''));
  label.append(node('span', first.name, 'label-name'), node('span', first.location + (sources.length > 1 ? ' 외 ' + (sources.length - 1) + '곳' : ''), 'label-loc'));
  label.setAttribute('aria-label', '출처 ' + first.name + ', ' + first.location);
  return label;
}
function focusQuestion(q) {
  if (exam.readOnly || exam.status !== 'question' || focusedQuestionId === q.id) return;
  focusedQuestionId = q.id;
  document.querySelectorAll('.rail-row.current').forEach(row => row.classList.remove('current'));
  $('row-' + q.id)?.classList.add('current');
  focusRequest = focusRequest.catch(() => {}).then(() => api('/api/focus', {examId: exam.examId, questionId: q.id})).catch(e => { if (!isStale(e)) error(e.message); });
}
function orderingValue(q) {
  try { const value = JSON.parse(drafts[q.id] || '[]'); return Array.isArray(value) ? value : []; } catch (_) { return []; }
}
function multiChoiceValue(q) {
  try { const value = JSON.parse(drafts[q.id] || '[]'); return Array.isArray(value) ? value : []; } catch (_) { return []; }
}
const answered = q => {
  if (q.responseFormat === 'multi_choice') return multiChoiceValue(q).length > 0;
  if (q.responseFormat !== 'ordering') return Boolean((drafts[q.id] || '').trim());
  const value = orderingValue(q);
  return value.length === q.blocks.length && new Set(value).size === q.blocks.length && value.every(item => Number.isInteger(item) && item >= 0 && item < q.blocks.length);
};
function displayAnswer(q, text) {
  if (q.responseFormat === 'multi_choice') {
    try { return JSON.parse(text || '[]').map(index => q.options[index - 1] || '알 수 없는 선택지').join(', '); } catch (_) { return '선택하지 않았어요.'; }
  }
  if (q.responseFormat !== 'ordering') return text;
  try { return JSON.parse(text || '[]').map(index => q.blocks[index] || '알 수 없는 블록').join(' → '); } catch (_) { return '아직 순서를 정하지 않았어요.'; }
}
function loadQuestionImages(q, box) {
  if (!Array.isArray(q.images)) return;
  q.images.forEach(image => {
    const figure = node('figure', undefined, 'question-image'), img = node('img');
    img.alt = image.alt || '문항 이미지'; figure.append(img); box.append(figure);
    const params = new URLSearchParams({examId: exam.examId, questionId: q.id, index: String(image.index)});
    fetch(API_ROOT + '/api/image?' + params, {headers: {'X-Exam-Token': token}}).then(response => {
      if (!response.ok) throw new Error('image');
      return response.blob();
    }).then(blob => { img.src = URL.createObjectURL(blob); })
      .catch(() => { figure.replaceChildren(node('figcaption', '문항 이미지를 불러오지 못했어요.')); });
  });
}
// Mermaid is kept as the question's source of truth, but the exam page renders
// a small safe subset locally so a graph never depends on a CDN or a remote
// script. Unsupported syntax is still shown as readable Mermaid source.
function mermaidToDiagram(source) {
  if (typeof source !== 'string') return null;
  const lines = source.replace(/^(\s*(?:graph|flowchart)\s+(?:TD|TB|BT|LR|RL))\s*;/i, '$1\n').split(/\r?\n/).map(line => line.trim()).filter(line => line && !line.startsWith('%%'));
  const header = lines.shift()?.match(/^(?:graph|flowchart)\s+(TD|TB|BT|LR|RL)\b/i);
  if (!header) return null;
  const direction = header[1].toUpperCase();
  const nodes = new Map(), edges = [];
  const token = raw => {
    const value = String(raw || '').trim();
    const match = value.match(/^([A-Za-z0-9_][A-Za-z0-9_-]{0,39})(?:\s*(?:\[\"?([^\]]*?)\"?\]|\(\((.*?)\)\)|\{(.*?)\}|\((.*?)\)))?$/);
    if (!match) return null;
    const id = match[1], label = (match[2] ?? match[3] ?? match[4] ?? match[5] ?? id).trim();
    if (!nodes.has(id) || label !== id) nodes.set(id, {id, label: label || id});
    return id;
  };
  let invalid = false;
  lines.flatMap(line => line.split(';')).forEach(statement => {
    const line = statement.trim(); if (!line) return;
    const chain = line.split(/\s*(-->|---|==>|-\.->)\s*/);
    if (chain.length >= 5) {
      let from = token(chain[0]);
      for (let i = 1; i < chain.length; i += 2) {
        const part = chain[i+1].match(/^(?:\|([^|]*)\|\s*)?(.+)$/);
        const to = part && token(part[2]);
        if (!from || !to) { invalid = true; return; }
        edges.push({from, to, label: part[1] || '', arrow: chain[i] !== '---'});
        from = to;
      }
      return;
    }
    let match = line.match(/^(.+?)\s*(-->|---|==>|-\.->)\s*(?:\|([^|]{0,200})\|\s*)?(.+)$/);
    let label = match?.[3] || '';
    if (!match) {
      match = line.match(/^(.+?)\s+--\s*([^>-]{0,200}?)\s*-->\s*(.+)$/);
      if (match) label = match[2].trim();
    }
    if (match) {
      const from = token(match[1]), to = token(match[4] || match[3]);
      if (!from || !to) { invalid = true; return; }
      edges.push({from, to, label, arrow: match[2] !== '---'});
    } else token(line);
  });
  if (invalid || !nodes.size || nodes.size > 40 || edges.length > 80) return null;
  return {direction, nodes: [...nodes.values()], edges};
}
function directionIsRL(direction) { return String(direction || '').toUpperCase() === 'RL'; }
function loadQuestionVisual(q, box) {
  const visual = q.visual;
  if (!visual || !['formula', 'table', 'code', 'diagram', 'mermaid'].includes(visual.kind)) return;
  const wrapper = node('div', undefined, 'question-visual');
  if (visual.kind !== 'diagram' && visual.kind !== 'mermaid') {
    const pre = node('pre', typeof visual.content === 'string' ? visual.content : JSON.stringify(visual.content, null, 2), 'visual-' + visual.kind);
    if (visual.language) pre.dataset.language = visual.language;
    wrapper.append(pre); box.append(wrapper); return;
  }
  const content = visual.kind === 'mermaid' ? mermaidToDiagram(visual.content) : visual.content;
  if (!content && visual.kind === 'mermaid') {
    wrapper.append(node('p', 'Mermaid 시각자료 원문', 'visual-caption'));
    wrapper.append(node('pre', visual.content || '', 'visual-mermaid'));
    box.append(wrapper); return;
  }
  if (!content || !Array.isArray(content.nodes) || !content.nodes.length) return;
  const svg = document.createElementNS(SVG, 'svg');
  const layout = diagramLayout(content);
  const {nodeWidth, nodeHeight, width, height, positions, horizontal} = layout;
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  // Fit the card: shrink a wide diagram to the card's width, but never blow a small one up.
  svg.style.maxWidth = `${width}px`;
  svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', '구조화된 흐름도');
  const defs = document.createElementNS(SVG, 'defs'), marker = document.createElementNS(SVG, 'marker');
  marker.setAttribute('id', 'arrow'); marker.setAttribute('viewBox', '0 0 10 10'); marker.setAttribute('refX', '9'); marker.setAttribute('refY', '5');
  marker.setAttribute('markerWidth', '6'); marker.setAttribute('markerHeight', '6'); marker.setAttribute('orient', 'auto-start-reverse');
  const arrow = document.createElementNS(SVG, 'path'); arrow.setAttribute('d', 'M 0 0 L 10 5 L 0 10 z'); arrow.setAttribute('fill', 'currentColor'); marker.append(arrow); defs.append(marker); svg.append(defs);
  const rl = directionIsRL(content.direction);
  (content.edges || []).forEach(edge => {
    const from = positions.get(edge.from), to = positions.get(edge.to); if (!from || !to) return;
    const line = document.createElementNS(SVG, 'line');
    const dx = to.x - from.x, dy = to.y - from.y;
    const inset = Math.min(.5, .5 / Math.max(Math.abs(dx)/nodeWidth, Math.abs(dy)/nodeHeight));
    line.setAttribute('x1', from.x + nodeWidth/2 + dx*inset);
    line.setAttribute('y1', from.y + nodeHeight/2 + dy*inset);
    line.setAttribute('x2', to.x + nodeWidth/2 - dx*inset);
    line.setAttribute('y2', to.y + nodeHeight/2 - dy*inset);
    line.setAttribute('stroke', 'currentColor'); line.setAttribute('stroke-width', '2');
    if (edge.arrow !== false) line.setAttribute('marker-end', 'url(#arrow)');
    svg.append(line);
    if (edge.label) {
      const label = document.createElementNS(SVG, 'text');
      label.setAttribute('x', horizontal ? (from.x + to.x + nodeWidth) / 2 : (from.x + to.x + nodeWidth) / 2 + 6);
      label.setAttribute('y', horizontal ? (from.y + to.y + nodeHeight) / 2 - 6 : (from.y + nodeHeight + to.y) / 2);
      label.setAttribute('text-anchor', horizontal ? 'middle' : 'start');
      label.setAttribute('class', 'edge-label');
      label.textContent = edge.label; svg.append(label);
    }
  });
  content.nodes.forEach(item => {
    const pos = positions.get(item.id); if (!pos) return;
    const rect = document.createElementNS(SVG, 'rect');
    rect.setAttribute('x', pos.x); rect.setAttribute('y', pos.y); rect.setAttribute('width', nodeWidth); rect.setAttribute('height', nodeHeight);
    rect.setAttribute('rx', String(Math.min(12, nodeHeight / 2))); rect.setAttribute('class', 'diagram-node'); svg.append(rect);
    const label = document.createElementNS(SVG, 'text');
    label.setAttribute('x', pos.x + nodeWidth / 2); label.setAttribute('y', pos.y + nodeHeight / 2);
    label.setAttribute('text-anchor', 'middle'); label.setAttribute('dominant-baseline', 'central');
    label.textContent = item.label ?? item.id; svg.append(label);
  });
  wrapper.append(svg); box.append(wrapper);
}
// Approximate rendered width of a label at the 14px diagram font: wide (Hangul, CJK) vs narrow characters.
function labelWidth(text) {
  return [...String(text ?? '')].reduce((sum, ch) => sum + (ch.codePointAt(0) > 0x2e7f ? 15 : 8.5), 0);
}
// Node size and positions sized to the diagram itself, not a fixed 760px canvas with 220px boxes: a
// five-node graph of single digits used to be 1280px wide and scrolled sideways inside the card.
function diagramLayout(content) {
  const horizontal = ['LR', 'RL'].includes(String(content.direction || '').toUpperCase());
  const given = key => Number.isFinite(Number(content[key])) ? Number(content[key]) : null;
  const longest = Math.max(...content.nodes.map(item => labelWidth(item.label ?? item.id)));
  const nodeWidth = given('nodeWidth') ?? Math.round(Math.min(220, Math.max(48, longest + 28)));
  const nodeHeight = given('nodeHeight') ?? 44;
  // Room between columns for the longest edge label, so a label never runs into a box.
  const edgeLabel = Math.max(0, ...(content.edges || []).map(edge => labelWidth(edge.label || '')));
  const hgap = horizontal ? Math.max(48, Math.round(edgeLabel) + 24) : 48, vgap = 36, pad = 20;
  const positions = new Map();
  // Questions may carry their own coordinates (graph exercises): keep them, size the canvas around them.
  if (content.nodes.every(item => Number.isFinite(Number(item.x)) && Number.isFinite(Number(item.y)))) {
    content.nodes.forEach(item => positions.set(item.id, {x: Number(item.x), y: Number(item.y)}));
    const xs = content.nodes.map(item => Number(item.x)), ys = content.nodes.map(item => Number(item.y));
    return {nodeWidth, nodeHeight, horizontal, positions,
      width: given('width') ?? Math.max(...xs) + nodeWidth + pad,
      height: given('height') ?? Math.max(...ys) + nodeHeight + pad};
  }
  // Otherwise lay a tree out by levels along its directed edges.
  const edges = Array.isArray(content.edges) ? content.edges : [];
  if (content.nodes.length >= 3 && edges.length >= content.nodes.length) {
    const n = content.nodes.length;
    const radius = Math.ceil(Math.hypot(nodeWidth+hgap, nodeHeight+vgap)/(2*Math.sin(Math.PI/n)));
    content.nodes.forEach((item, i) => {
      const angle = 2*Math.PI*i/n - Math.PI/2;
      positions.set(item.id, {x: pad+radius*(1+Math.cos(angle)), y: pad+radius*(1+Math.sin(angle))});
    });
    return {nodeWidth, nodeHeight, horizontal, positions, width: 2*(pad+radius)+nodeWidth, height: 2*(pad+radius)+nodeHeight};
  }
  const incoming = new Set(edges.map(edge => edge.to));
  const children = new Map();
  edges.forEach(edge => { if (!children.has(edge.from)) children.set(edge.from, []); children.get(edge.from).push(edge.to); });
  const roots = content.nodes.map(item => item.id).filter(id => !incoming.has(id));
  const levels = [], seen = new Set();
  let frontier = roots.length ? roots : [content.nodes[0].id];
  while (frontier.length) {
    const level = [...new Set(frontier)].filter(id => id !== undefined && !seen.has(id));
    if (!level.length) break;
    level.forEach(id => seen.add(id)); levels.push(level);
    frontier = level.flatMap(id => children.get(id) || []);
  }
  content.nodes.forEach(item => { if (!seen.has(item.id)) { seen.add(item.id); levels.push([item.id]); } });
  const widest = Math.max(...levels.map(level => level.length));
  const along = (count, size, gap) => count * size + (count - 1) * gap;
  if (horizontal) {
    const width = along(levels.length, nodeWidth, hgap) + 2 * pad, height = along(widest, nodeHeight, vgap) + 2 * pad;
    const rl = directionIsRL(content.direction);
    levels.forEach((level, column) => {
      const top = (height - along(level.length, nodeHeight, vgap)) / 2;
      level.forEach((id, row) => positions.set(id, {
        x: rl ? width - pad - nodeWidth - column * (nodeWidth + hgap) : pad + column * (nodeWidth + hgap),
        y: top + row * (nodeHeight + vgap),
      }));
    });
    return {nodeWidth, nodeHeight, horizontal, positions, width, height};
  }
  const width = along(widest, nodeWidth, hgap) + 2 * pad, height = along(levels.length, nodeHeight, vgap) + 2 * pad;
  levels.forEach((level, row) => {
    const left = (width - along(level.length, nodeWidth, hgap)) / 2;
    level.forEach((id, column) => positions.set(id, {x: left + column * (nodeWidth + hgap), y: pad + row * (nodeHeight + vgap)}));
  });
  return {nodeWidth, nodeHeight, horizontal, positions, width, height};
}
// A saved choice is an option number or the option text.
function chosen(q) {
  const text = drafts[q.id] || '';
  return /^\d+$/.test(text) && q.options[Number(text) - 1] !== undefined ? Number(text) : q.options.indexOf(text) + 1;
}
function progress() {
  const count = Number.isInteger(exam.answeredCount) ? exam.answeredCount : exam.questions.filter(answered).length;
  $('progress-fill').style.setProperty('--fill', (exam.questions.length ? count / exam.questions.length * 100 : 0) + '%');
  if (exam.readOnly) { $('progress').textContent = '제출한 답안과 채점 결과예요'; return; }
  $('progress').textContent = exam.webStarted === false ? exam.questionCount + '문항을 준비했어요'
    : exam.status === 'question' ? exam.questions.length + '문항 중 ' + count + '문항의 정답을 확인했어요'
    : exam.status === 'grading' ? (exam.feedback?.length ? '확인 가능한 결과가 있어요' : '채점을 기다리고 있어요') : '채점이 끝났어요';
}
function formatDuration(seconds) {
  seconds = Math.max(0, Math.floor(Number(seconds) || 0));
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds % 3600 / 60), secs = seconds % 60;
  return (hours ? String(hours).padStart(2, '0') + ':' : '') + String(minutes).padStart(2, '0') + ':' + String(secs).padStart(2, '0');
}
function updateClock() {
  if (!exam || !Number.isFinite(Number(exam.elapsedSeconds))) { $('time-panel').hidden = true; return; }
  const running = exam.status === 'question' && !exam.readOnly && clockSyncedAt;
  const elapsed = Number(exam.elapsedSeconds) + (running ? Math.floor((Date.now() - clockSyncedAt) / 1000) : 0);
  $('time-panel').hidden = false; $('elapsed-time').textContent = formatDuration(elapsed);
  const limited = Number.isFinite(Number(exam.timeLimitSeconds)) && Number(exam.timeLimitSeconds) > 0;
  $('limit-clock').hidden = !limited;
  if (!limited) return;
  const remaining = Math.max(0, Number(exam.timeLimitSeconds) - elapsed), overtime = Math.max(0, elapsed - Number(exam.timeLimitSeconds));
  $('limit-label').textContent = overtime ? '제한 시간 초과' : '남은 시간';
  $('remaining-time').textContent = overtime ? '+' + formatDuration(overtime) : formatDuration(remaining);
  $('limit-clock').classList.toggle('overtime', overtime > 0);
}
function syncClock(data) {
  clearInterval(clockTimer); clockTimer = null; clockBaseElapsed = Number.isFinite(Number(data.elapsedSeconds)) ? Number(data.elapsedSeconds) : null;
  clockSyncedAt = Date.now(); updateClock();
  if (data.status === 'question' && !data.readOnly && clockBaseElapsed !== null) clockTimer = setInterval(updateClock, 1000);
}
function saveDraft(retried = false) {
  if (exam.readOnly || exam.status !== 'question' || exam.webStarted === false) return Promise.resolve();
  const draft = {...drafts};
  const version = editVersion;
  saving = saving.catch(() => {}).then(async () => {
    $('saved').textContent = '답안을 저장하고 있어요…';
    let result;
    try { result = await api('/api/draft', {examId: exam.examId, answers: draft, revision}); }
    catch (e) {
      if (retried || !isStale(e)) throw e;
      const current = await api('/api/exam');
      if (current.examId !== exam.examId || current.status !== 'question') { render(current); dirty = false; return; }
      // Keep what this window changed since it loaded; take the other window's answers for everything else.
      const loaded = exam.drafts || {}, merged = {...(current.drafts || {})};
      Object.entries(draft).forEach(([id, value]) => { if (value !== (loaded[id] || '')) merged[id] = value; });
      revision = current.revision;
      result = await api('/api/draft', {examId: exam.examId, answers: merged, revision});
      exam.drafts = {...merged};
      if (Object.keys(merged).some(id => (drafts[id] || '') !== merged[id])) { drafts = {...drafts, ...merged}; render({...exam, drafts: merged, revision: result.revision}); }
    }
    revision = result.revision;
    dirty = editVersion !== version;
    $('saved').textContent = dirty ? '새로 쓴 답안도 저장하고 있어요…' : '답안 저장 완료';
    $('saved').classList.remove('failed');
    if (!dirty) clearBackup();
    error('');
  });
  // A failed save blocks this submission; the answers stay in this tab and the next edit retries.
  saving.catch(e => {
    $('saved').textContent = '저장하지 못했어요 · 답안은 이 창에 보관 중'; $('saved').classList.add('failed');
    if (!isStale(e)) error(e.message);
  });
  return saving;
}
function setDraft(q, value) {
  if (submitting || exam.readOnly || exam.status !== 'question') return;
  focusQuestion(q);
  drafts[q.id] = value;
  editVersion++; backup();
  $('row-' + q.id).replaceWith(navRow(q, exam.questions.indexOf(q)));
  progress(); resetConfirm(); clearTimeout(timer);
  dirty = true; $('saved').textContent = '답안 변경됨';
  timer = setTimeout(saveDraft, 500);
}
function confusionIcon() {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', '0 0 44 32'); svg.setAttribute('aria-hidden', 'true'); svg.classList.add('confusion-mark');
  const eye = document.createElementNS(SVG, 'path'); eye.setAttribute('d', 'M3 16 Q12 5 22 5 Q32 5 41 16 Q32 27 22 27 Q12 27 3 16');
  const line = document.createElementNS(SVG, 'path'); line.setAttribute('d', 'M22 1 V31'); svg.append(eye, line); return svg;
}
function confusionButton(q) {
  const button = node('button', undefined, 'confusion-toggle'); button.type = 'button';
  button.append(confusionIcon(), node('span', '헷갈렸어요'));
  const update = confused => { button.classList.toggle('selected', confused); button.setAttribute('aria-pressed', String(confused)); };
  update((exam.confusedIds || []).includes(q.id)); button.disabled = exam.readOnly || exam.status !== 'question' || (exam.feedback || []).some(item => item.questionId === q.id);
  button.addEventListener('click', async () => {
    if (button.disabled) return;
    const confused = !(exam.confusedIds || []).includes(q.id); button.disabled = true;
    try {
      const result = await api('/api/confusion', {examId: exam.examId, questionId: q.id, confused});
      exam.confusedIds = result.confusedIds; update(confused);
    } catch (e) { error(e.message); }
    finally { button.disabled = exam.readOnly || exam.status !== 'question' || (exam.feedback || []).some(item => item.questionId === q.id); }
  });
  return button;
}
function define(list, term, text, className) { list.append(node('dt', term), node('dd', text, className)); }
function options(q, feedback) {
  const answering = exam.status === 'question' && !exam.readOnly && !feedback, list = node('ol', undefined, 'options' + (answering ? '' : ' graded'));
  // The question text names the group, so a screen reader hears the question before each option.
  list.setAttribute('role', q.responseFormat === 'multi_choice' ? 'group' : 'radiogroup'); list.setAttribute('aria-labelledby', 'q-text-' + q.id);
  q.options.forEach((option, n) => {
    const row = node(answering ? 'label' : 'div', undefined, 'option');
    if (answering) {
      const input = node('input');
      input.type = q.responseFormat === 'multi_choice' ? 'checkbox' : 'radio'; input.name = 'answer-' + q.id; input.value = String(n + 1);
      input.checked = q.responseFormat === 'multi_choice' ? multiChoiceValue(q).includes(n + 1) : chosen(q) === n + 1;
      input.addEventListener('change', () => {
        if (q.responseFormat !== 'multi_choice') return setDraft(q, input.value);
        const values = multiChoiceValue(q).filter(value => value !== n + 1);
        if (input.checked) values.push(n + 1);
        values.sort((a, b) => a - b); setDraft(q, JSON.stringify(values));
      });
      row.append(input);
    }
    row.append(node('span', String(n + 1), 'bubble'), node('span', option, 'option-text'));
    if (!answering) {
      // Words, not only fill and colour, say which option was mine and which was right.
      if ((q.responseFormat === 'multi_choice' ? multiChoiceValue(q).includes(n + 1) : chosen(q) === n + 1)) { row.classList.add('is-mine'); row.append(node('span', '내 답', 'option-tag mine')); }
      if (feedback && option === feedback.answer) { row.classList.add('is-answer'); row.append(node('span', '정답', 'option-tag answer')); }
    }
    const item = node('li'); item.append(row); list.append(item);
  });
  return list;
}
function orderingInput(q, index) {
  const wrap = node('div', undefined, 'ordering-input'), help = node('p', '블록을 끌어 순서 칸에 놓거나, 블록과 칸을 차례로 눌러 주세요.', 'ordering-help');
  const bank = node('div', undefined, 'ordering-bank'), slots = node('ol', undefined, 'ordering-slots');
  let order = orderingValue(q).map(item => Number.isInteger(item) && item >= 0 && item < q.blocks.length ? item : null);
  order = Array.from({length: q.blocks.length}, (_, slot) => order[slot] ?? null);
  let selected = -1, dragging = -1;
  const save = () => setDraft(q, JSON.stringify(order));
  const place = (block, slot) => {
    if (block < 0) return;
    const oldSlot = order.indexOf(block), previous = order[slot];
    if (oldSlot >= 0) order[oldSlot] = previous === null ? null : previous;
    else if (previous !== null) order[slot] = null;
    order[slot] = block; selected = dragging = -1; save(); draw();
  };
  const draw = () => {
    bank.replaceChildren(...q.blocks.map((text, block) => {
      if (order.includes(block)) return null;
      const button = node('button', text, 'order-block' + (selected === block ? ' selected' : ''));
      button.type = 'button'; button.draggable = true; button.addEventListener('dragstart', () => { dragging = block; });
      button.addEventListener('click', () => { selected = selected === block ? -1 : block; draw(); }); return button;
    }).filter(Boolean));
    slots.replaceChildren(...order.map((block, slot) => {
      const item = node('li', undefined, 'order-slot' + (block === null ? '' : ' filled'));
      item.addEventListener('dragover', event => event.preventDefault()); item.addEventListener('drop', event => { event.preventDefault(); place(dragging, slot); });
      const button = node('button', (slot + 1) + '. ' + (block === null ? '여기에 놓기' : q.blocks[block]), 'order-slot-button');
      button.type = 'button'; button.setAttribute('aria-label', (slot + 1) + '번째 순서 칸');
      button.addEventListener('click', () => block === null ? place(selected, slot) : (order[slot] = null, selected = -1, save(), draw()));
      item.append(button); return item;
    }));
  };
  wrap.append(help, node('p', '아직 배치하지 않은 블록', 'ordering-label'), bank, node('p', '정해진 순서', 'ordering-label'), slots); draw(); return wrap;
}
function answerInput(q, index) {
  if (q.responseFormat === 'ordering') return orderingInput(q, index);
  const input = node(q.type === 'short' ? 'input' : 'textarea', undefined, q.responseFormat === 'code' ? 'code' : q.type === 'short' ? 'short' : 'essay');
  if (q.type === 'short') input.type = 'text'; else input.rows = 4;
  if (q.responseFormat === 'code') input.spellcheck = false;
  input.maxLength = 50000; input.value = drafts[q.id] || '';
  input.setAttribute('aria-label', (index + 1) + '번 답안'); input.setAttribute('aria-describedby', 'q-text-' + q.id);
  input.placeholder = q.responseFormat === 'code' ? '코드를 써 주세요' : q.type === 'short' ? '답' : '답을 문장으로 써 주세요';
  const wrap = node('div', undefined, 'answer-field'), limit = node('p', '답안은 50,000자까지 쓸 수 있어요. 더 쓴 내용은 저장되지 않아요.', 'field-limit');
  limit.hidden = input.value.length < 50000;
  input.addEventListener('input', () => { limit.hidden = input.value.length < 50000; setDraft(q, input.value); });
  wrap.append(input, limit);
  return wrap;
}
function myAnswer(list, q) {
  if (q.responseFormat !== 'choice' && q.responseFormat !== 'multi_choice') define(list, '내 답', answered(q) ? displayAnswer(q, drafts[q.id]) : '답을 쓰지 않았어요.', q.responseFormat === 'code' && answered(q) ? 'code' : '');
  else if (!chosen(q)) define(list, '내 답', '답을 고르지 않았어요.');
}
function result(q, feedback) {
  // Correct answers fold away so the paper reads as a wrong-answer review; the red ○ still marks them.
  const correct = feedback.outcome === 'correct', box = node(correct ? 'details' : 'div', undefined, 'result'), list = node('dl');
  const label = OUTCOME[feedback.outcome] || '결과를 확인했어요';
  const outcome = node(correct ? 'summary' : 'p', undefined, 'outcome ' + feedback.outcome);
  outcome.id = 'outcome-' + q.id; if (!correct) outcome.tabIndex = -1;
  outcome.append(feedback.outcome === 'pending' ? label : label + ' ' + feedback.score + '/' + feedback.points + '점');
  if (correct) outcome.append(' ', node('span', '해설 보기', 'more'));
  box.append(outcome);
  myAnswer(list, q);
  define(list, '정답', feedback.answer, q.responseFormat === 'code' ? 'code' : '');
  define(list, '해설', feedback.explanation);
  box.append(list);
  if (feedback.criteria.length) {
    const criteria = node('ul', undefined, 'criteria');
    feedback.criteria.forEach(c => {
      const item = node('li', undefined, c.met ? 'met' : 'unmet');
      item.append(node('strong', c.criterion), node('span', c.feedback)); criteria.append(item);
    });
    box.append(criteria);
  }
  feedback.evidence.forEach(ref => {
    const figure = node('figure', undefined, 'evidence'), quote = node('blockquote'), caption = node('figcaption');
    quote.append(node('span', ref.quote));
    caption.append(sourceLabel([ref]));
    figure.append(caption, quote); box.append(figure);
  });
  return box;
}
// Time bars share one scale per exam, so their lengths compare exactly.
function timeBar(q) {
  const times = Object.values(exam.questionTimes || {}).map(Number).filter(Number.isFinite), seconds = Number(exam.questionTimes?.[q.id]);
  if (!Number.isFinite(seconds)) return null;
  const bar = node('span', undefined, 'time-bar'), track = node('span', undefined, 'time-track');
  track.style.setProperty('--len', seconds / Math.max(...times, 1) * 100 + '%');
  bar.append(node('span', '풀이 ' + formatDuration(seconds), 'time-text'), track);
  return bar;
}
function questionItem(q, index, feedback) {
  const item = node('li', undefined, 'question' + (feedback ? ' is-' + feedback.outcome : '')), body = node('div', undefined, 'body'), text = node('p', q.question, 'q-text');
  text.id = 'q-text-' + q.id;
  item.id = 'q-' + index;
  item.addEventListener('pointerdown', () => focusQuestion(q)); item.addEventListener('focusin', () => focusQuestion(q));
  const head = node('div', undefined, 'question-head'), meta = node('div', undefined, 'q-meta');
  meta.append(node('span', q.typeLabel || '객관식', 'kind'), node('span', q.points + '점', 'points'));
  const label = sourceLabel(q.sources);
  head.append(node('span', String(index + 1), 'num'));
  if (label) head.append(label);
  head.append(meta);
  const side = node('div', undefined, 'q-side'), bar = timeBar(q);
  if (bar) side.append(bar);
  side.append(confusionButton(q)); head.append(side);
  body.append(head, text);
  const imageBox = node('div', undefined, 'question-images'); body.append(imageBox); loadQuestionVisual(q, imageBox); loadQuestionImages(q, imageBox);
  if (q.code) { const pre = node('pre', q.code); if (q.language) pre.dataset.language = q.language; body.append(pre); }
  const answerable = exam.status === 'question' && !exam.readOnly && !feedback;
  if (q.responseFormat === 'choice' || q.responseFormat === 'multi_choice') body.append(options(q, feedback));
  else if (answerable) body.append(answerInput(q, index));
  if (answerable) body.append(answerButton(q));
  if (feedback) body.append(result(q, feedback));
  else if (exam.status !== 'question' || exam.readOnly) {
    // The notice above the paper already says the exam is grading or archived; say it once, not per question.
    const list = node('dl'); myAnswer(list, q);
    if (list.childElementCount) body.append(list);
  }
  const qError = node('p', '', 'q-error'); qError.id = 'q-error-' + q.id; qError.setAttribute('role', 'alert'); qError.hidden = true; body.append(qError);
  item.append(body);
  return item;
}
function navRow(q, index, feedback) {
  const state = feedback ? (feedback.outcome in STATE ? feedback.outcome : 'pending') : answered(q) ? 'answered' : 'blank';
  const row = node('li', undefined, 'rail-row is-' + state + (focusedQuestionId === q.id ? ' current' : '')), link = node('a', undefined, 'rail-link');
  row.id = 'row-' + q.id;
  link.href = '#q-' + index; link.id = 'jump-' + index;
  link.addEventListener('click', () => focusQuestion(q));
  // Band length is the question's share of the points, so the rail shows where the weight sits.
  const maxPoints = Math.max(...exam.questions.map(item => Number(item.points) || 0), 1), seconds = Number(exam.questionTimes?.[q.id]);
  const strip = node('span', undefined, 'rail-band ' + band(q.sources?.[0]?.name)); strip.style.setProperty('--len', String((Number(q.points) || 0) / maxPoints));
  link.append(node('span', String(index + 1), 'rail-num'), node('span', q.typeLabel || '객관식', 'rail-type'),
    node('span', Number.isFinite(seconds) ? formatDuration(seconds) : '', 'rail-time'),
    node('span', feedback ? STATE[state] : state === 'answered' ? '답함' : '비어 있음', 'rail-state'), strip);
  row.append(link);
  return row;
}
async function submitQuestion(q, button) {
  if (submitting || exam.readOnly || exam.status !== 'question' || (exam.feedback || []).some(item => item.questionId === q.id)) return;
  if (!answered(q)) { questionError(q, '먼저 답을 입력해주세요.'); return; }
  submitting = true; button.disabled = true; document.body.classList.add('busy'); clearTimeout(timer); error(''); questionError(q, '');
  try {
    await focusRequest;
    await saveDraft();
    const text = drafts[q.id] || '';
    try { render(await api('/api/answer', {examId: exam.examId, questionId: q.id, text, revision})); }
    catch (e) {
      if (!isStale(e)) throw e;
      // Not started yet, answers moved on elsewhere, or the exam changed: catch up once, then answer if it still applies.
      let current = await api('/api/exam');
      if (current.examId === exam.examId && current.webStarted === false) current = await api('/api/start', {examId: exam.examId});
      const open = current.examId === exam.examId && current.status === 'question' && !(current.feedback || []).some(item => item.questionId === q.id);
      if (open) { revision = current.revision; render(await api('/api/answer', {examId: exam.examId, questionId: q.id, text, revision})); }
      else render(current);
    }
    $('outcome-' + q.id)?.focus?.();
  } catch (e) { questionError(q, e.message); button.disabled = false; }
  finally { submitting = false; document.body.classList.remove('busy'); }
}
function answerButton(q) {
  const button = node('button', '답 제출하고 정답 보기', 'button question-submit'); button.type = 'button';
  button.addEventListener('click', () => submitQuestion(q, button)); return button;
}
function render(data) {
  exam = data; exam.confusedIds = data.confusedIds || []; revision = data.revision;
  drafts = Object.fromEntries(data.questions.map(q => [q.id, data.drafts[q.id] || '']));
  const finished = data.status === 'finished', feedback = Object.fromEntries((data.feedback || []).map(item => [item.questionId, item]));
  $('title').textContent = data.title; $('bar-title').textContent = data.title + ' 연습 시험'; document.title = data.title + ' 연습 시험';
  sourceOrder = [...new Set(data.questions.flatMap(q => (q.sources || []).map(s => s.name)))];
  $('total').textContent = '수업자료에서 만든 연습 시험 ' + (data.questionCount || data.questions.length) + '문항, 100점 만점이에요. 실제 학교 시험이나 예상 기출이 아니에요.';
  const ready = data.webStarted === false;
  $('phase').textContent = ready ? '시작 전' : ({question: '시험 진행 중', grading: '채점 기다리는 중', finished: '채점 완료'}[data.status] || data.status);
  $('exam').classList.toggle('answering', data.status === 'question' && !data.readOnly && !ready);
  $('start-panel').hidden = !ready;
  $('start').disabled = starting;
  $('questions').hidden = ready;
  $('nav').hidden = ready;
  $('time-panel').hidden = ready;
  $('questions').replaceChildren(...data.questions.map((q, i) => questionItem(q, i, feedback[q.id])));
  $('nav').replaceChildren(...data.questions.map((q, i) => navRow(q, i, feedback[q.id])));
  // Immediate-feedback exams have no final submit; the rail still ends on its own closing line below empty space.
  const immediate = data.immediateFeedback !== false;
  $('submit-area').hidden = ready || data.status !== 'question' || data.readOnly;
  $('submit').hidden = immediate;
  $('submit-help').textContent = immediate ? '문항마다 답을 제출하면 바로 정답과 해설을 볼 수 있어요.' : '제출하면 답안을 고칠 수 없어요.';
  if (data.status !== 'question') $('saved').textContent = '';
  resetConfirm(); progress();
  $('notice').hidden = data.status === 'question';
  $('sets-link').hidden = !data.collectionId;
  syncClock(data);
  $('notice').classList.toggle('grading', data.status === 'grading');
  if (data.status === 'grading') $('notice').textContent = '답안을 잘 받았어요. Codex가 평가 기준을 확인해 채점하면 이 화면에 결과가 나타나요. 채점이 시작되지 않으면 대화에서 “시험 채점해줘”라고 말해주세요.';
  const provisional = data.status === 'grading' && data.summary;
  $('score').hidden = !(finished || provisional); $('review').hidden = true;
  if (finished || provisional) {
    const counts = data.summary.counts;
    $('notice').textContent = (provisional ? '현재 자동 채점된 결과예요. ' + (data.pendingCount || 0) + '개 문항은 추가 채점 중이에요. ' : '') + '맞은 문항 ' + counts.correct + '개, 일부만 맞은 문항 ' + counts.partial + '개, 틀린 문항 ' + counts.incorrect + '개예요. 기준별 평가와 수업자료 근거를 함께 확인해보세요.';
    $('score-got').textContent = data.summary.score; $('score-total').textContent = ' / 100';
    const seen = new Set(), items = [];
    data.summary.review.forEach(entry => {
      if (seen.has(entry.concept)) return;
      seen.add(entry.concept);
      const item = node('li'), labels = node('span', undefined, 'review-sources');
      const unique = [...new Map(entry.sources.map(s => [s.name + '\u0000' + s.location, s])).values()];
      labels.append(...unique.map(s => sourceLabel([s], 'small')));
      item.append(node('strong', entry.concept), labels);
      items.push(item);
    });
    $('review-list').replaceChildren(...items); $('review').hidden = !items.length;
  }
}
function resetConfirm() {
  $('confirm-text').hidden = true; $('cancel').hidden = true;
  $('submit').textContent = '답안 제출하기'; delete $('submit').dataset.armed;
}
async function submit() {
  if (submitting || exam.readOnly) return;
  // First press explains what cannot be undone; the second press submits.
  if (!$('submit').dataset.armed) {
    const blank = exam.questions.map((q, i) => answered(q) ? '' : (i + 1) + '번').filter(Boolean);
    $('confirm-text').textContent = (blank.length ? blank.join(', ') + ' 문항이 비어 있어요. 빈 답안은 미응답으로 제출돼요. ' : '') + '제출하면 답안을 고칠 수 없어요.';
    $('confirm-text').hidden = false; $('cancel').hidden = false;
    $('submit').textContent = '제출하기'; $('submit').dataset.armed = String(Date.now());
    return;
  }
  // A double click lands both presses here; only a deliberate second press submits.
  if (Date.now() - Number($('submit').dataset.armed) < 600) return;
  const submittedAnswers = {...drafts};
  submitting = true; document.body.classList.add('busy');
  $('exam').querySelectorAll('input,textarea,button').forEach(el => { el.disabled = true; });
  clearTimeout(timer); error('');
  try {
    await focusRequest;
    await saveDraft();
    try { render(await api('/api/submit', {examId: exam.examId, answers: submittedAnswers, revision})); }
    catch (e) {
      if (!isStale(e)) throw e;
      const current = await api('/api/exam');
      // Already submitted (another window, or a retried click): show the result. Otherwise submit on the current revision.
      if (current.examId === exam.examId && current.status === 'question') { revision = current.revision; render(await api('/api/submit', {examId: exam.examId, answers: submittedAnswers, revision})); }
      else render(current);
    }
    clearBackup(); $('notice').focus?.();
  } catch (e) { error(e.message); $('exam').querySelectorAll('input,textarea,button').forEach(el => { el.disabled = false; }); }
  finally { submitting = false; document.body.classList.remove('busy'); }
}
$('submit').addEventListener('click', submit);
$('cancel').addEventListener('click', () => { resetConfirm(); $('submit').focus?.(); });
$('start').addEventListener('click', async () => {
  if (starting || !exam || exam.webStarted !== false) return;
  starting = true; $('start').disabled = true; document.body.classList.add('busy'); error('');
  try { render(await api('/api/start', {examId: exam.examId})); }
  catch (e) {
    if (!isStale(e)) { error(e.message); $('start').disabled = false; return; }
    // The conversation moved to another exam (or this one began elsewhere): start the one on screen now.
    try {
      const current = await api('/api/exam');
      render(current.webStarted === false ? await api('/api/start', {examId: current.examId}) : current);
      error('');
    } catch (again) { error(again.message); $('start').disabled = false; }
  }
  finally { starting = false; document.body.classList.remove('busy'); }
});
window.addEventListener('beforeunload', event => {
  if (exam?.status === 'question' && dirty) { event.preventDefault(); event.returnValue = ''; }
});
(async () => {
  // The local server may still be starting when the window opens: try a few times before saying so.
  for (let attempt = 0; ; attempt++) {
    try { render(await api('/api/exam')); break; }
    catch (e) {
      if (attempt < 4) { await new Promise(done => setTimeout(done, 500 * (attempt + 1))); continue; }
      $('title').textContent = '시험지를 불러오는 중이에요'; $('submit-area').hidden = true; error(e.message); return;
    }
  }
  restoreBackup();
  if (exam.readOnly || exam.status === 'finished') return;
  const poll = async () => {
    if (exam.status === 'finished') return;
    if (document.hidden) { setTimeout(poll, 3000); return; }
    let stopped = false;
    try {
      const data = await api('/api/exam');
      // The conversation moved to a newer exam: show it rather than leaving a dead page.
      if (data.examId !== exam.examId) { render(data); error(''); return; }
      // Answers are locked once the status changes, so a full redraw cannot lose typing.
      if (!submitting && (data.status !== exam.status || (data.feedback || []).length !== (exam.feedback || []).length)) render(data);
      stopped = exam.status === 'finished';
    } catch (e) { error(e.message); }
    finally { if (!stopped) setTimeout(poll, 3000); }
  };
  setTimeout(poll, 3000);
})();
