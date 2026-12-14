'use strict';

const storageKey = 'xiazi.study.v1';
const byId = id => document.getElementById(id);
const views = ['intro', 'quiz', 'learning', 'results'];
let lesson, active = null, attempts = [], storageAvailable = true;

function textElement(tag, text, className) {
  const element = document.createElement(tag);
  element.textContent = text;
  if (className) element.className = className;
  return element;
}

function showMessage(text) { byId('message').textContent = text; }
function shuffled(values) {
  const result = [...values];
  for (let i = result.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [result[i], result[j]] = [result[j], result[i]];
  }
  return result;
}

function validSession(session) {
  if (!session || typeof session.id !== 'string' || !Number.isFinite(Date.parse(session.started_at)) ||
      !Array.isArray(session.items) || session.items.length !== 5 ||
      !['pre', 'learn', 'post', 'results'].includes(session.stage) ||
      !Number.isInteger(session.index) || session.index < 0 || session.index >= 5) return false;
  const ids = session.items.map(item => item && item.id);
  if (new Set(ids).size !== 5 || !ids.every(id => typeof id === 'string') ||
      !session.items.every(item => item && typeof item.gloss_zh === 'string' && typeof item.character === 'string')) return false;
  for (const phase of ['pre', 'post']) {
    const questions = session[phase + '_questions'], answers = session[phase + '_answers'];
    if (!Array.isArray(questions) || questions.length !== 5 || !answers || typeof answers !== 'object' || Array.isArray(answers)) return false;
    if (new Set(questions.map(question => question && question.id)).size !== 5) return false;
    for (const question of questions) {
      if (!question || !ids.includes(question.id) || !Array.isArray(question.options) || question.options.length !== 4 ||
          new Set(question.options).size !== 4 || !question.options.includes(question.id) ||
          !question.options.every(id => ids.includes(id))) return false;
    }
    if (!Object.entries(answers).every(([id, choice]) => questions.some(question => question.id === id && question.options.includes(choice)))) return false;
  }
  if (session.stage !== 'pre' && Object.keys(session.pre_answers).length !== 5) return false;
  if (session.stage === 'results' && (Object.keys(session.post_answers).length !== 5 || !Number.isFinite(Date.parse(session.completed_at)))) return false;
  return true;
}

function restore() {
  try {
    const raw = localStorage.getItem(storageKey);
    if (!raw) return;
    const stored = JSON.parse(raw);
    if (!stored || stored.schema_version !== 1 || !Array.isArray(stored.attempts)) throw new Error('invalid records');
    attempts = stored.attempts.filter(record => validSession(record) && record.stage === 'results').slice(0, 20);
    if (stored.active && validSession(stored.active) && stored.active.lesson_revision === lesson.revision) active = { ...stored.active, items: lesson.items };
    else if (stored.active) showMessage('上次练习与当前材料不一致或记录不完整，可以重新开始。');
  } catch (error) {
    if (error instanceof SyntaxError || error.message === 'invalid records') showMessage('本机记录无法读取，本次可以重新开始练习。');
    else { storageAvailable = false; showMessage('浏览器未允许本机存储。本次仍可练习，但刷新后不会保留进度。'); }
  }
}

function save() {
  if (!storageAvailable) return;
  try { localStorage.setItem(storageKey, JSON.stringify({ schema_version: 1, active, attempts })); }
  catch { storageAvailable = false; showMessage('本机记录保存失败。本次仍可练习，完成后可导出记录。'); }
}

function grade(session, phase) {
  return session[phase + '_questions'].filter(question => session[phase + '_answers'][question.id] === question.id).length;
}

function start() {
  const ids = lesson.items.map(item => item.id);
  const questions = () => shuffled(ids).map(id => ({ id, options: shuffled([id, ...shuffled(ids.filter(other => other !== id)).slice(0, 3)]) }));
  const pre = questions(), post = questions();
  if (pre.every((question, index) => question.id === post[index].id)) post.push(post.shift());
  active = { id: crypto.randomUUID(), lesson_id: lesson.id, lesson_title: lesson.title, lesson_revision: lesson.revision,
    dictionary_sha256: lesson.dictionary_sha256, items: lesson.items, started_at: new Date().toISOString(),
    stage: 'pre', index: 0, pre_questions: pre, post_questions: post, pre_answers: {}, post_answers: {} };
  save(); render(); byId('quiz').scrollIntoView({ block: 'start' });
}

function sourceLine(item) {
  return `${item.source.title} 字头${item.source.dictionary_entry_id} · PDF第${item.source.pdf_page}页 · 书内第${item.source.printed_page}页`;
}

function sourceLink(item) {
  const link = textElement('a', '核对词典条目');
  link.href = item.lookup_url; link.target = '_blank'; link.rel = 'noopener noreferrer';
  return link;
}

function renderQuiz() {
  const phase = active.stage, question = active[phase + '_questions'][active.index];
  const item = lesson.items.find(value => value.id === question.id);
  byId('quizTitle').textContent = phase === 'pre' ? '前测' : '后测';
  byId('questionCount').textContent = `${active.index + 1} / 5`;
  byId('quizProgress').value = Object.keys(active[phase + '_answers']).length;
  byId('questionGlyph').textContent = item.character;
  byId('options').replaceChildren();
  for (const optionId of question.options) {
    const option = lesson.items.find(value => value.id === optionId);
    const label = document.createElement('label'); label.className = 'option';
    const radio = document.createElement('input'); radio.type = 'radio'; radio.name = 'answer'; radio.value = option.id;
    radio.checked = active[phase + '_answers'][question.id] === option.id;
    radio.addEventListener('change', () => {
      active[phase + '_answers'][question.id] = option.id;
      byId('quizProgress').value = Object.keys(active[phase + '_answers']).length;
      byId('next').disabled = false; save();
    });
    label.append(radio, textElement('span', option.gloss_zh)); byId('options').append(label);
  }
  byId('previous').disabled = active.index === 0;
  byId('next').disabled = !active[phase + '_answers'][question.id];
  byId('next').textContent = active.index === 4 ? (phase === 'pre' ? '提交前测' : '提交后测') : '下一题';
}

function renderLearning() {
  byId('notes').replaceChildren(...lesson.takeaways.map(note => textElement('p', note)));
  byId('learningItems').replaceChildren();
  for (const item of lesson.items) {
    const row = document.createElement('article'); row.className = 'study-item';
    const copy = document.createElement('div'); copy.className = 'study-copy';
    copy.append(textElement('h3', item.gloss_zh), textElement('p', item.unicode, 'source-line'),
      textElement('p', sourceLine(item), 'source-line'), sourceLink(item));
    const figure = document.createElement('figure'); figure.className = 'source-image';
    const image = document.createElement('img'); image.src = item.image_url; image.alt = `原书字头${item.source.dictionary_entry_id}的局部图`;
    image.width = 345; image.height = 105;
    figure.append(image, textElement('figcaption', '原书局部 · 转录已目视核对，未经专家审校'));
    row.append(textElement('div', item.character, 'study-glyph'), copy, figure); byId('learningItems').append(row);
  }
}

function renderResults() {
  const pre = grade(active, 'pre'), post = grade(active, 'post'), delta = post - pre;
  byId('scoreSummary').replaceChildren();
  for (const [label, score] of [['前测', `${pre} / 5`], ['后测', `${post} / 5`], ['答对题数变化', `${delta > 0 ? '+' : ''}${delta} 题`]]) {
    const value = textElement('p', label); value.append(textElement('strong', score)); byId('scoreSummary').append(value);
  }
  byId('answerReview').replaceChildren();
  for (const question of active.post_questions) {
    const item = active.items.find(value => value.id === question.id);
    const chosen = active.items.find(value => value.id === active.post_answers[question.id]);
    const row = document.createElement('article'); row.className = 'review-row';
    const copy = document.createElement('div');
    copy.append(textElement('h3', chosen.id === item.id ? '本题答对' : '本题答错'),
      textElement('p', `你的选择：${chosen.gloss_zh}`), textElement('p', `字典释义：${item.gloss_zh}`),
      textElement('p', sourceLine(item), 'source-line'), sourceLink(item));
    row.append(textElement('div', item.character, 'study-glyph'), copy); byId('answerReview').append(row);
  }
}

function renderHistory() {
  byId('historyRows').replaceChildren();
  byId('export').disabled = attempts.length === 0; byId('clearHistory').disabled = attempts.length === 0;
  if (!attempts.length) byId('historyRows').append(textElement('p', '暂无已完成记录。', 'history-empty'));
  for (const record of attempts) {
    const row = document.createElement('div'); row.className = 'history-row';
    row.append(textElement('span', new Date(record.completed_at).toLocaleString('zh-CN')),
      textElement('span', `前测 ${grade(record, 'pre')}/5 → 后测 ${grade(record, 'post')}/5`));
    byId('historyRows').append(row);
  }
}

function render() {
  const stage = active ? active.stage : 'intro';
  for (const id of views) byId(id).hidden = id !== (stage === 'pre' || stage === 'post' ? 'quiz' : stage === 'learn' ? 'learning' : stage);
  for (const item of document.querySelectorAll('[data-stage]')) {
    if (item.dataset.stage === stage) item.setAttribute('aria-current', 'step'); else item.removeAttribute('aria-current');
  }
  if (stage === 'pre' || stage === 'post') renderQuiz();
  if (stage === 'learn') renderLearning();
  if (stage === 'results') renderResults();
  renderHistory();
}

byId('start').addEventListener('click', start);
byId('again').addEventListener('click', start);
byId('previous').addEventListener('click', () => { if (active.index > 0) { active.index--; save(); render(); } });
byId('quizForm').addEventListener('submit', event => {
  event.preventDefault();
  const phase = active.stage, question = active[phase + '_questions'][active.index];
  if (!active[phase + '_answers'][question.id]) return;
  if (active.index < 4) active.index++;
  else if (phase === 'pre') { active.stage = 'learn'; active.index = 0; }
  else {
    active.stage = 'results'; active.completed_at = new Date().toISOString();
    attempts = [structuredClone(active), ...attempts.filter(record => record.id !== active.id)].slice(0, 20);
  }
  save(); render(); byId(active.stage === 'learn' ? 'learning' : active.stage === 'results' ? 'results' : 'quiz').scrollIntoView({ block: 'start' });
});
byId('beginPost').addEventListener('click', () => { active.stage = 'post'; active.index = 0; save(); render(); byId('quiz').scrollIntoView({ block: 'start' }); });
byId('export').addEventListener('click', () => {
  const data = { schema_version: 1, exported_at: new Date().toISOString(), scope: 'Local dictionary exercise only; repeated items; not OCR accuracy or validated learning efficacy.',
    attempts: attempts.map(record => ({ ...record, pre_correct: grade(record, 'pre'), post_correct: grade(record, 'post') })) };
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = 'xiazi-study-records.json'; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
byId('clearHistory').addEventListener('click', () => {
  if (!confirm('清除当前浏览器中的已完成学习记录？未完成的练习会保留。')) return;
  attempts = []; if (active && active.stage === 'results') active = null;
  save(); render();
});

const knowledgeStorageKey = 'xiazi.knowledge.v1';
let library = null, currentTopic = 'history', currentArticle = null;
let readingState = { read: [], answers: {} }, knowledgeStorageAvailable = true;
let sourceMap = new Map(), articleMap = new Map(), articleSourceIds = [];
const rememberedArticles = new Map();

function libraryMessage(message) { byId('libraryMessage').textContent = message; }

function saveReading() {
  if (!knowledgeStorageAvailable) return;
  try {
    localStorage.setItem(knowledgeStorageKey, JSON.stringify({ schema_version: 1,
      revision: library.revision, ...readingState }));
  } catch {
    knowledgeStorageAvailable = false;
    libraryMessage('阅读记录未能保存，当前仍可阅读和答题；刷新后进度可能丢失。');
  }
}

function updateReadingProgress() {
  byId('readingProgress').textContent = `已读 ${readingState.read.length} / ${library.articles.length} 篇 · 已答 ${Object.keys(readingState.answers).length} 题`;
  if (currentArticle) {
    const read = readingState.read.includes(currentArticle.id);
    byId('markRead').textContent = read ? '已读 · 撤销' : '标记已读';
    byId('markRead').setAttribute('aria-pressed', String(read));
  }
}

function sourceReferences(ids) {
  const refs = textElement('span', '', 'source-references');
  for (const id of ids) {
    const source = sourceMap.get(id);
    if (!source) continue;
    const button = textElement('button', `[${articleSourceIds.indexOf(id) + 1}]`, 'source-reference');
    button.type = 'button'; button.title = source.title;
    button.setAttribute('aria-label', `查看出处：${source.title}`);
    button.addEventListener('click', () => {
      const target = byId(`reading-source-${id}`);
      if (target) {
        byId('sourceDetails').open = true;
        target.focus({ preventScroll: true }); target.scrollIntoView({ block: 'center' });
      }
    });
    refs.append(button);
  }
  return refs;
}

function matchingArticles() {
  const query = byId('readingSearch').value.trim().normalize('NFKC').toLocaleLowerCase();
  return library.articles.filter(article => article.category === currentTopic &&
    [article.title, article.summary, ...article.sections.map(section => section.heading + section.text)]
      .join(' ').normalize('NFKC').toLocaleLowerCase().includes(query));
}

function renderReadingIndex() {
  const articles = matchingArticles();
  byId('readingResultCount').textContent = `共 ${articles.length} 篇`;
  byId('clearReadingSearch').disabled = byId('readingSearch').value.length === 0;
  const nav = byId('readingIndex'); nav.replaceChildren();
  for (const article of articles) {
    const link = textElement('a', '', 'reading-entry'); link.href = `#article=${article.id}`;
    if (article.id === currentArticle?.id) link.setAttribute('aria-current', 'page');
    link.append(textElement('span', article.title), textElement('small',
      `${article.kind}${readingState.read.includes(article.id) ? ' · 已读' : ''}`));
    nav.append(link);
  }
  byId('readingEmpty').hidden = articles.length !== 0;
}

function filterReading() {
  if (!library || currentTopic === 'exercise') return;
  const articles = matchingArticles();
  byId('readingNoResults').hidden = articles.length !== 0;
  if (!articles.length) {
    currentArticle = null;
    byId('readingArticle').hidden = true;
    renderReadingIndex(); return;
  }
  const article = articles.find(item => item.id === currentArticle?.id) ||
    articles.find(item => item.id === rememberedArticles.get(currentTopic)) || articles[0];
  if (currentArticle?.id !== article.id) {
    renderReadingArticle(article);
    // Keep the visible article's permalink in sync without moving search focus.
    history.replaceState(null, '', `#article=${article.id}`);
  } else {
    byId('readingArticle').hidden = false;
    renderReadingIndex();
  }
}

function renderKnowledgeFeedback() {
  const answer = readingState.answers[currentArticle.id];
  const feedback = byId('knowledgeFeedback');
  feedback.replaceChildren(); feedback.removeAttribute('data-correct');
  if (!Number.isInteger(answer)) return;
  const quiz = currentArticle.quiz, correct = answer === quiz.answer_index;
  feedback.dataset.correct = String(correct);
  feedback.append(textElement('strong', correct ? '答对了。' : `再核对一下。正确答案：${quiz.options[quiz.answer_index]}。`),
    document.createTextNode(` ${quiz.explanation} `), sourceReferences(quiz.source_ids));
}

function renderArticleImages(article) {
  const gallery = byId('articleImages'); gallery.replaceChildren();
  const images = (lesson.heritage_images || []).filter(image => image.article_ids.includes(article.id));
  gallery.hidden = images.length === 0;
  gallery.classList.toggle('heritage-gallery-pair', images.length > 1);
  for (const item of images) {
    const figure = document.createElement('figure'); figure.className = 'heritage-photo';
    const fullImage = document.createElement('a'); fullImage.className = 'heritage-image-link';
    fullImage.href = item.image_url; fullImage.target = '_blank'; fullImage.rel = 'noopener noreferrer';
    fullImage.setAttribute('aria-label', `查看${item.title}大图（新窗口）`);
    const image = document.createElement('img'); image.src = item.image_url; image.alt = item.alt;
    image.width = item.width; image.height = item.height; image.decoding = 'async';
    image.addEventListener('error', () => {
      fullImage.replaceChildren(textElement('p', '图片暂无法加载，可通过下方来源链接查看原图。', 'heritage-image-unavailable'));
    }, {once: true});
    const caption = document.createElement('figcaption');
    caption.append(textElement('strong', item.title), textElement('p', item.caption, 'heritage-caption'));
    const credit = textElement('p', `摄影：${item.author} · `, 'heritage-credit');
    credit.append(document.createTextNode('网页缩放版 · '));
    for (const [index, [label, url]] of [[item.license, item.license_url], ['图片来源', item.source_url]].entries()) {
      const link = textElement('a', label); link.href = url; link.target = '_blank'; link.rel = 'noopener noreferrer';
      if (index > 0) credit.append(document.createTextNode(' · '));
      credit.append(link);
    }
    caption.append(credit); fullImage.append(image); figure.append(fullImage, caption); gallery.append(figure);
  }
}

function renderReadingArticle(article) {
  currentArticle = article;
  rememberedArticles.set(article.category, article.id);
  // Number citations once, including the timeline and quiz, so references stay consistent.
  articleSourceIds = [...new Set([...article.source_ids,
    ...article.sections.flatMap(section => section.source_ids), ...article.quiz.source_ids,
    ...(article.show_timeline ? library.events.flatMap(event => event.source_ids) : [])])];
  byId('readingArticle').hidden = false;
  byId('readingNoResults').hidden = true;
  byId('articleKind').textContent = article.kind;
  byId('readingTitle').textContent = article.title;
  byId('articleSummary').textContent = article.summary;
  renderArticleImages(article);
  const body = byId('articleBody'); body.replaceChildren();
  if (article.category === 'stories') body.append(textElement('p', library.story_policy, 'story-note'));
  for (const section of article.sections) {
    const block = document.createElement('section');
    const paragraph = textElement('p', section.text);
    paragraph.append(document.createTextNode(' '), sourceReferences(section.source_ids));
    block.append(textElement('h3', section.heading), paragraph); body.append(block);
  }
  byId('timelineSection').hidden = !article.show_timeline;
  byId('historyTimeline').replaceChildren();
  if (article.show_timeline) for (const event of library.events) {
    const item = document.createElement('li');
    const copy = textElement('div', '', 'timeline-copy');
    const paragraph = textElement('p', event.text); paragraph.append(sourceReferences(event.source_ids));
    copy.append(textElement('h4', event.title), paragraph);
    item.append(textElement('span', event.date, 'timeline-date'), copy); byId('historyTimeline').append(item);
  }
  byId('scriptEvidence').hidden = !article.show_dictionary_figure;
  byId('sourceDetails').open = false;
  byId('sourceCount').textContent = `（${articleSourceIds.length}项 · 未经专家审校）`;
  byId('articleSources').replaceChildren();
  for (const id of articleSourceIds) {
    const source = sourceMap.get(id), item = document.createElement('li');
    item.id = `reading-source-${id}`; item.tabIndex = -1;
    const url = new URL(source.url, location.origin);
    const link = textElement('a', `${source.publisher} · ${source.title}`);
    if (url.protocol === 'https:' || source.url === '/study#exercise') {
      link.href = source.url;
      if (url.origin !== location.origin) { link.target = '_blank'; link.rel = 'noopener noreferrer'; }
    }
    item.append(link, textElement('p', source.note, 'muted')); byId('articleSources').append(item);
  }
  const quiz = article.quiz;
  byId('knowledgeQuestion').textContent = quiz.question;
  byId('knowledgeOptions').replaceChildren();
  quiz.options.forEach((option, index) => {
    const label = textElement('label', '', 'knowledge-option');
    const radio = document.createElement('input'); radio.type = 'radio'; radio.name = 'knowledgeAnswer';
    radio.value = String(index); radio.checked = readingState.answers[article.id] === index;
    radio.addEventListener('change', () => {
      byId('checkKnowledgeAnswer').disabled = false;
      byId('knowledgeFeedback').replaceChildren();
      byId('knowledgeFeedback').removeAttribute('data-correct');
    });
    label.append(radio, textElement('span', option)); byId('knowledgeOptions').append(label);
  });
  byId('checkKnowledgeAnswer').disabled = !Number.isInteger(readingState.answers[article.id]);
  renderKnowledgeFeedback();
  byId('relatedReading').replaceChildren(textElement('h3', '继续阅读'));
  for (const id of article.related_ids || []) {
    const next = articleMap.get(id), link = textElement('a', next.title);
    link.href = `#article=${id}`; byId('relatedReading').append(link);
  }
  const exerciseLink = textElement('a', '进入五字识字练习'); exerciseLink.href = '#exercise';
  byId('relatedReading').append(exerciseLink);
  updateReadingProgress(); renderReadingIndex();
}

function selectTopic(topic, articleId) {
  const exercise = topic === 'exercise';
  if (!exercise && (!library || !library.categories.some(category => category.id === topic))) return;
  const topicChanged = currentTopic !== topic;
  currentTopic = topic;
  for (const tab of byId('studyTopics').querySelectorAll('[role="tab"]')) {
    const selected = tab.dataset.topic === topic;
    tab.setAttribute('aria-selected', String(selected)); tab.tabIndex = selected ? 0 : -1;
  }
  byId('knowledgePanel').hidden = exercise; byId('exercisePanel').hidden = !exercise;
  if (exercise) return;
  byId('knowledgePanel').setAttribute('aria-labelledby', `topic-${topic}`);
  if (topicChanged) byId('readingSearch').value = '';
  byId('topicSummary').textContent = library.categories.find(category => category.id === topic).summary;
  const article = articleMap.get(articleId) || articleMap.get(rememberedArticles.get(topic)) ||
    library.articles.find(item => item.category === topic);
  if (articleId && !matchingArticles().some(item => item.id === articleId)) byId('readingSearch').value = '';
  renderReadingArticle(article);
  if (!articleId) filterReading();
}

function positionReadingContent() {
  const exercise = currentTopic === 'exercise';
  const heading = byId(exercise ? 'lessonTitle' : 'readingTitle');
  if (heading.closest('[hidden]')) return;
  heading.focus({ preventScroll: true });
  const compact = window.matchMedia('(max-width:700px)').matches;
  const target = byId(exercise ? 'exercisePanel' : compact ? 'readingArticle' : 'studyTopics');
  // Keep the desktop directory and category tabs visible; on mobile open the full article heading.
  if (exercise || compact || target.getBoundingClientRect().top < 24 ||
      heading.getBoundingClientRect().bottom > window.innerHeight - 24) {
    target.scrollIntoView({ block: 'start' });
  }
}

function routeReading(event) {
  if (!library) return;
  const hash = location.hash.slice(1), params = new URLSearchParams(hash);
  if (hash === 'exercise') selectTopic('exercise');
  else {
    const article = articleMap.get(params.get('article'));
    if (article) selectTopic(article.category, article.id);
    else selectTopic(library.categories.some(category => category.id === params.get('topic')) ? params.get('topic') : 'history');
  }
  if (event && document.activeElement?.getAttribute('role') !== 'tab') {
    positionReadingContent();
  }
}

function initKnowledge() {
  library = lesson.knowledge_library;
  if (library?.schema_version !== 1 || !library.articles?.length || !library.categories?.length || !library.sources?.length) throw new Error('invalid knowledge');
  articleMap = new Map(library.articles.map(article => [article.id, article]));
  sourceMap = new Map(library.sources.map(source => [source.id, source]));
  libraryMessage('');
  try {
    const raw = localStorage.getItem(knowledgeStorageKey);
    if (raw) {
      const stored = JSON.parse(raw);
      if (!stored || stored.schema_version !== 1 || !Array.isArray(stored.read) || !stored.answers ||
          typeof stored.answers !== 'object' || Array.isArray(stored.answers)) throw new Error('invalid reading records');
      if (stored.revision === library.revision || (library.compatible_revisions || []).includes(stored.revision)) {
        readingState.read = [...new Set(stored.read.filter(id => articleMap.has(id)))];
        for (const [id, answer] of Object.entries(stored.answers)) {
          if (articleMap.has(id) && Number.isInteger(answer) && answer >= 0 && answer < articleMap.get(id).quiz.options.length) readingState.answers[id] = answer;
        }
      }
    }
  } catch (error) {
    if (error instanceof SyntaxError || error.message === 'invalid reading records') libraryMessage('上次阅读记录无法读取，本次可重新标记。识字练习记录不受影响。');
    else { knowledgeStorageAvailable = false; libraryMessage('浏览器未允许本机存储，本次仍可阅读和答题。'); }
  }
  updateReadingProgress(); routeReading();
}

byId('studyTopics').addEventListener('click', event => {
  const tab = event.target.closest('[data-topic]');
  if (!tab || !lesson) return;
  const hash = tab.dataset.topic === 'exercise' ? '#exercise' : `#topic=${tab.dataset.topic}`;
  if (location.hash === hash) selectTopic(tab.dataset.topic); else location.hash = hash;
  if (!library && tab.dataset.topic === 'exercise') selectTopic('exercise');
});
byId('studyTopics').addEventListener('keydown', event => {
  const tabs = [...byId('studyTopics').querySelectorAll('[role="tab"]:not(:disabled)')];
  const index = tabs.indexOf(document.activeElement);
  if (index < 0) return;
  let next;
  if (event.key === 'ArrowRight') next = (index + 1) % tabs.length;
  if (event.key === 'ArrowLeft') next = (index + tabs.length - 1) % tabs.length;
  if (event.key === 'Home') next = 0;
  if (event.key === 'End') next = tabs.length - 1;
  if (next !== undefined) { event.preventDefault(); tabs[next].focus(); tabs[next].click(); }
});
byId('readingSearch').addEventListener('input', filterReading);
for (const id of ['readingIndex', 'relatedReading']) byId(id).addEventListener('click', event => {
  const link = event.target.closest('a');
  if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey ||
      !link || link.getAttribute('href') !== location.hash) return;
  event.preventDefault(); positionReadingContent();
});
byId('clearReadingSearch').addEventListener('click', () => {
  byId('readingSearch').value = ''; filterReading(); byId('readingSearch').focus();
});
byId('retryStudy').addEventListener('click', () => location.reload());
byId('markRead').addEventListener('click', () => {
  if (!currentArticle) return;
  const id = currentArticle.id;
  readingState.read = readingState.read.includes(id) ? readingState.read.filter(value => value !== id) : [...readingState.read, id];
  saveReading(); updateReadingProgress(); renderReadingIndex();
});
byId('knowledgeQuizForm').addEventListener('submit', event => {
  event.preventDefault();
  const selected = byId('knowledgeOptions').querySelector('input:checked');
  if (!selected || !currentArticle) return;
  readingState.answers[currentArticle.id] = Number(selected.value);
  saveReading(); updateReadingProgress(); renderKnowledgeFeedback();
});
window.addEventListener('hashchange', routeReading);

(async () => {
  try {
    const response = await fetch('/assets/study_lesson.json', { cache: 'no-store' });
    if (!response.ok) throw new Error('lesson unavailable');
    lesson = await response.json();
    if (lesson.schema_version !== 1 || lesson.items.length !== 5 || new Set(lesson.items.map(item => item.id)).size !== 5) throw new Error('invalid lesson');
    byId('lessonTitle').textContent = lesson.title; byId('material').textContent = lesson.material; byId('scope').textContent = lesson.scope_note;
    restore(); render(); byId('start').disabled = false;
    try { initKnowledge(); }
    catch {
      library = null;
      libraryMessage('历史阅读材料暂时不可用，可以继续五字识字练习，或刷新重试。');
      byId('retryStudy').hidden = false;
      selectTopic('exercise');
      for (const tab of byId('studyTopics').querySelectorAll('[data-topic]')) tab.disabled = tab.dataset.topic !== 'exercise';
    }
  } catch {
    libraryMessage('研学材料暂时无法加载，请刷新页面重试，或返回查字。');
    byId('retryStudy').hidden = false;
    byId('start').disabled = true;
  }
})();
