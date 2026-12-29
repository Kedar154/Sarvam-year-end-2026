const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const paths = {
  'arrow-right': '<path d="M4 12h16m-6-6 6 6-6 6"/>',
  github: '<path d="M9 19c-5 1-5-2-7-2m14 5v-4c0-1-.3-1.7-.8-2.2 3-.3 6-1.5 6-6.5a5 5 0 0 0-1.4-3.5A5 5 0 0 0 19.7 2S18.6 1.7 16 3.4a13 13 0 0 0-7 0C6.4 1.7 5.3 2 5.3 2a5 5 0 0 0-.1 3.8 5 5 0 0 0-1.4 3.5c0 5 3 6.2 6 6.5C9.3 16.3 9 17 9 18v4"/>',
  moon: '<path d="M20.5 13A8.5 8.5 0 0 1 11 3.5 8.5 8.5 0 1 0 20.5 13Z"/>',
  sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5"/>',
  menu: '<path d="M4 6h16M4 12h16M4 18h16"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  play: '<path d="m8 4 12 8-12 8Z"/>',
  home: '<path d="m3 10 9-7 9 7v10H3Z"/><path d="M9 20v-7h6v7"/>',
  chat: '<path d="M21 11a8 8 0 0 1-8 8H7l-4 3V11a9 9 0 0 1 18 0Z"/><path d="M7 9h10M7 13h7"/>',
  board: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16M15 4v16M5 8h2m4 3h2m4-3h2"/>',
  book: '<path d="M12 5c-3-2-6-2-10-1v15c4-1 7-1 10 1 3-2 6-2 10-1V4c-4-1-7-1-10 1Zm0 0v15"/>',
  graph: '<circle cx="12" cy="12" r="3"/><circle cx="4" cy="4" r="2"/><circle cx="20" cy="4" r="2"/><circle cx="4" cy="20" r="2"/><circle cx="20" cy="20" r="2"/><path d="m6 6 4 4m4 0 4-4M6 18l4-4m4 0 4 4"/>',
  people: '<circle cx="9" cy="7" r="3"/><path d="M3 21v-3a6 6 0 0 1 12 0v3m2-17a3 3 0 0 1 0 6m2 11v-3a6 6 0 0 0-3-5"/>',
  map: '<path d="m3 5 6-2 6 3 6-2v15l-6 2-6-3-6 2Zm6-2v15M15 6v15"/>',
  bolt: '<path d="m13 2-9 12h7l-1 8 10-12h-7Z"/>',
  sliders: '<path d="M4 6h8m5 0h3M4 12h3m5 0h8M4 18h10m5 0h1"/><circle cx="14" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="16" cy="18" r="2"/>',
  sprout: '<path d="M12 22V12C6 13 3 9 3 4c6-1 9 3 9 8 0-6 3-9 9-9 1 6-3 10-9 10"/>',
  shield: '<path d="m12 2 9 4v6c0 5-5 8-9 10-4-2-9-5-9-10V6Z"/><path d="m8 12 3 3 5-6"/>',
  code: '<path d="m8 6-6 6 6 6m8-12 6 6-6 6M14 3l-4 18"/>',
  fingerprint: '<path d="M4 10a8 8 0 0 1 16 0m-12 1a4 4 0 0 1 8 0v5m-4-5v7m-8-4c0 4 1 6 3 8m1-8c0 3 0 5 2 7m6-2 1 3m3-8v4"/>',
  layers: '<path d="m12 2 10 6-10 6L2 8Zm-10 11 10 6 10-6M2 18l10 6 10-6"/>',
  compass: '<circle cx="12" cy="12" r="10"/><path d="m16 8-3 5-5 3 3-5Z"/>',
  pointer: '<path d="m4 2 16 11-8 1-4 8Z"/>',
  branch: '<circle cx="6" cy="4" r="2"/><circle cx="6" cy="20" r="2"/><circle cx="18" cy="5" r="2"/><path d="M6 6v12m0-5h6a6 6 0 0 0 6-6"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
  mic: '<rect x="9" y="2" width="6" height="13" rx="3"/><path d="M5 10v2a7 7 0 0 0 14 0v-2m-7 9v3m-4 0h8"/>',
  terminal: '<rect x="2" y="3" width="20" height="18" rx="2"/><path d="m6 8 4 4-4 4m7 0h5"/>',
  folder: '<path d="M2 7V4h7l3 3h10v13H2Z"/>',
  globe: '<circle cx="12" cy="12" r="10"/><ellipse cx="12" cy="12" rx="4" ry="10"/><path d="M2 12h20"/>',
  file: '<path d="M4 2h10l6 6v14H4Zm10 0v6h6M8 13h8M8 17h6"/>',
  search: '<circle cx="10" cy="10" r="7"/><path d="m15 15 6 6"/>',
  reset: '<path d="M3 11a9 9 0 1 1 2 7M3 4v7h7"/>',
  check: '<path d="m4 12 5 5L20 6"/>'
};
function icon(name) { return `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${paths[name] || paths.code}</svg>`; }
function hydrateIcons(root = document) { $$('[data-icon]', root).forEach(el => { el.innerHTML = icon(el.dataset.icon); }); }
hydrateIcons();
const esc = text => String(text).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
const themeButton = $('.theme-toggle');
function syncThemeButton() {
  const dark = document.documentElement.dataset.theme === 'dark';
  themeButton.innerHTML = icon(dark ? 'sun' : 'moon');
  themeButton.setAttribute('aria-label', `Switch to ${dark ? 'light' : 'dark'} mode`);
  $('meta[name="theme-color"]').content = dark ? '#1c2020' : '#faf9f6';
}
themeButton.addEventListener('click', () => {
  const theme = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem('kalo-site-theme', theme); } catch {}
  syncThemeButton();
});
syncThemeButton();
const systemTheme = matchMedia('(prefers-color-scheme: dark)');
systemTheme.addEventListener('change', event => {
  try { if (localStorage.getItem('kalo-site-theme')) return; } catch {}
  document.documentElement.dataset.theme = event.matches ? 'dark' : 'light'; syncThemeButton();
});
$('.menu-toggle').addEventListener('click', () => {
  const open = $('.mobile-nav').hidden;
  $('.mobile-nav').hidden = !open;
  $('.menu-toggle').setAttribute('aria-expanded', String(open));
  $('.menu-toggle').setAttribute('aria-label', open ? 'Close menu' : 'Open menu');
  $('.menu-toggle').innerHTML = icon(open ? 'close' : 'menu');
});
function closeMenu() {
  $('.mobile-nav').hidden = true;
  $('.menu-toggle').setAttribute('aria-expanded', 'false');
  $('.menu-toggle').setAttribute('aria-label', 'Open menu');
  $('.menu-toggle').innerHTML = icon('menu');
}
$$('.mobile-nav a').forEach(a => a.addEventListener('click', closeMenu));
document.addEventListener('keydown', event => { if (event.key === 'Escape') closeMenu(); });
$('.back-top').addEventListener('click', () => window.scrollTo({ top:0, behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' }));

let heroAnswer = null;
function heroClassroom() {
  return `<div class="hero-chat-layout"><div class="hero-chat"><div class="pane-title"><img src="assets/priya-peacock.png" alt="Priya">Priya <span class="quiet">Your thinking partner</span></div><div class="chat-bubble user">Add a cache to the product list endpoint.<br>We have until next week.</div><div class="agent-message"><img src="assets/priya-peacock.png" alt=""><div><b>Priya <span class="quiet">just now</span></b><p>There’s time to get comfortable with caching. You design the important bits. I’ll build around your decisions.</p></div></div><div class="task-tag">${icon('book')} A little room to think together <span>↗</span></div><div class="fake-composer">Message Priya… ${icon('mic')}</div></div><div class="hero-lesson"><div class="pane-title">${icon('book')} Classroom <span class="pill teal-bg">You Lead</span></div><div class="lesson-eyebrow"><span>PRODUCT CACHING</span><span>DECISION 1 OF 3</span></div><h3>What belongs in a cache key?</h3><p>Your endpoint accepts a category and sort order. How do you keep different product lists separate?</p><div class="hero-options"><button class="hero-option" data-hero-answer="wrong"><span class="option-letter">A</span> Use one key for every product list</button><button class="hero-option" data-hero-answer="correct"><span class="option-letter">B</span> Include the category and sort order</button><button class="hero-option" data-hero-answer="other"><span class="option-letter">C</span> Use a fresh random key each time</button></div><div id="hero-feedback" aria-live="polite"></div><div class="lesson-bottom"><span>Go on. Try an answer.</span><button data-open-demo>Open the full demo ↗</button></div></div></div>`;
}
function renderHero(tab = 'classroom') {
  $$('[data-preview-tab]').forEach(button => { button.classList.toggle('selected', button.dataset.previewTab === tab); button.setAttribute('aria-pressed', String(button.dataset.previewTab === tab)); });
  const root = $('#hero-workspace');
  if (tab === 'classroom' || tab === 'chat') root.innerHTML = heroClassroom();
  else if (tab === 'home') root.innerHTML = `<div class="demo-sample-home"><img src="assets/priya-peacock.png" alt="Priya" style="height:65px;margin:0 auto 18px;image-rendering:pixelated"><h3>What shall we build today?</h3><p>Your agents are ready. Bring a task, and Kalo will help decide where to move fast and where to make room for learning.</p><button class="button primary" data-open-demo>Give your team a task ${icon('arrow-right')}</button><p class="simulation-note">Sample workspace preview</p></div>`;
  else if (tab === 'tasks') root.innerHTML = `<div class="preview-tasks"><h3>A place for every task.</h3><div class="demo-board"><div><h3>To do</h3><article>API documentation<p>Waiting for your brief.</p></article></div><div><h3>Needs you</h3><article>Product cache<p>3 design decisions to explore.</p><span class="pill teal-bg">Classroom</span></article></div><div><h3>Done</h3><article>Payment bug<p>Agent result ready to review.</p><span class="pill rose">Direct</span></article></div></div></div>`;
  else root.innerHTML = `<div class="hero-skill-preview"><span class="small-label">ILLUSTRATIVE PROFILE</span><h3 style="margin-top:12px">Your growth has a memory.</h3><p>Independent thinking, assisted answers, and learning exposure each tell a different part of the story.</p>${[['Caching',30,'Still exploring'],['API design',65,'Practiced'],['Databases',45,'Building confidence']].map(([name,width,label]) => `<div class="hero-skill-row"><span>${name}</span><div><i style="width:${width}%"></i></div><small>${label}</small></div>`).join('')}<button class="text-link" style="margin-top:22px" data-open-demo>Explore your evidence ${icon('arrow-right')}</button></div>`;
  if (heroAnswer && (tab === 'classroom' || tab === 'chat')) markHeroAnswer(heroAnswer);
}
function markHeroAnswer(answer) {
  heroAnswer = answer;
  $$('[data-hero-answer]').forEach(button => button.classList.toggle(button.dataset.heroAnswer === 'correct' ? 'correct' : 'wrong', button.dataset.heroAnswer === answer));
  $('#hero-feedback').innerHTML = `<p class="hero-feedback">${answer === 'correct' ? 'Exactly. A different category or sort order needs a different cache entry.' : answer === 'wrong' ? 'One shared key mixes different lists. What makes each request unique?' : 'A random key prevents reuse. Think about what changes the returned list.'}</p>`;
}
renderHero();
$$('[data-preview-tab]').forEach(button => button.addEventListener('click', () => renderHero(button.dataset.previewTab)));
$('#hero-workspace').addEventListener('click', event => { const button = event.target.closest('[data-hero-answer]'); if (button) markHeroAnswer(button.dataset.heroAnswer); });

let activeProfile = 'beginner';
let highRisk = false;
const hours = [1,24,72,144];
const timeLabels = ['1 hour','1 day','3 days','6 days'];
function getMode(profile, time, risk) {
  if (risk || time < 4 || profile === 'strong') return 'direct';
  if (profile === 'beginner' && time >= 48) return 'lead';
  return 'assist';
}
const modeNames = {direct:'Direct',assist:'Assist',lead:'You Lead'};
const modeClasses = {direct:'rose',assist:'amber',lead:'teal-bg'};
function updateEngine() {
  const index = Number($('#deadline').value);
  const mode = getMode(activeProfile, hours[index], highRisk);
  $('#deadline-value').textContent = timeLabels[index];
  $('#deadline').setAttribute('aria-valuetext', timeLabels[index]);
  $('#result-pill').textContent = modeNames[mode];
  $('#result-pill').className = `pill ${modeClasses[mode]}`;
  $('#result-heading').textContent = mode === 'direct' ? 'Let’s get this shipped.' : mode === 'assist' ? 'Your judgment. A little support.' : 'There’s time to make it yours.';
  $('#result-copy').textContent = mode === 'direct' ? highRisk ? 'The stakes are high. Your agent handles implementation, and you review and approve the result.' : hours[index] < 4 ? 'It’s due in an hour. This is a moment to deliver, so your agent takes the work.' : 'You’re already sharp at this. Let the agent handle the implementation while you keep the final say.' : mode === 'assist' ? 'Make the key design decisions, then let your agent build around them. A little practice, right inside real work.' : `Caching is new to you, and there are ${timeLabels[index]} to go. Let’s design it together before your agent builds.`;
  $('#result-action').innerHTML = `${mode === 'direct' ? 'See the Direct path' : mode === 'assist' ? 'Try an assisted decision' : 'Explore Classroom'} ${icon('arrow-right')}`;
}
$('#deadline').addEventListener('input', updateEngine);
$$('[data-profile]').forEach(button => button.addEventListener('click', () => { activeProfile = button.dataset.profile; $$('[data-profile]').forEach(b => b.setAttribute('aria-pressed', String(b === button))); updateEngine(); }));
$('#risk-switch').addEventListener('click', () => { highRisk = !highRisk; $('#risk-switch').setAttribute('aria-checked', String(highRisk)); updateEngine(); });
updateEngine();

const tourData = {
  classroom: ['kalo-classroom.jpg','Classroom','Kalo Classroom alongside an agent conversation, showing a design question and feedback','A little room to think together. Work through real design decisions, right beside your agent.','#647f57'],
  home: ['kalo-main-dashboard.jpg','Home','Kalo home dashboard with the task composer and getting started checklist','A calm place to start. Bring a task, choose an agent, and see what needs your attention.','#9bafbf'],
  chat: ['kalo-agent-chats.jpg','Chats','Kalo agent chat with completed task, work log, and session controls','More than a chat thread. Keep the context, follow the work, and talk through what comes next.','#b1a18b'],
  tasks: ['kalo-tasks-tab.jpg','Tasks','Kalo task board with tasks organized by status','One board for the whole team. Follow tasks from the first decision to the finished result.','#b3a177'],
  agents: ['kalo-agents.jpg','Agents','Kalo roster showing Priya, Kalo Coder, and SQLite Guardian','Give your agents a role and a tool. A coding team with room for different strengths.','#91aaa1'],
  town: ['kalo-world.png','The town','Kalo pixel town with agents, houses, trees, and lights','Everyone has a face, a house, and a little corner of the world. Walk up and say hello.','#526e5c']
};
function setTour(name, focus = false) {
  const data = tourData[name];
  $$('#tour [role=tab]').forEach(tab => { const selected = tab.dataset.tour === name; tab.setAttribute('aria-selected', String(selected)); tab.tabIndex = selected ? 0 : -1; if (focus && selected) tab.focus(); });
  $('#tour-panel').setAttribute('aria-labelledby', `tab-${name}`);
  $('#tour-image').src = `assets/${data[0]}`;
  $('#tour-image').alt = data[2];
  $('#tour-window-title').textContent = `Kalo / ${data[1]}`;
  $('#tour-caption').textContent = data[3];
  $('#tour-panel').style.background = data[4];
}
$$('[data-tour]').forEach(tab => tab.addEventListener('click', () => setTour(tab.dataset.tour)));
$('.tour-tabs').addEventListener('keydown', event => {
  const tabs = $$('[data-tour]');
  const current = tabs.indexOf(document.activeElement);
  if (current < 0) return;
  let next;
  if (event.key === 'ArrowRight') next = (current + 1) % tabs.length;
  if (event.key === 'ArrowLeft') next = (current - 1 + tabs.length) % tabs.length;
  if (event.key === 'Home') next = 0;
  if (event.key === 'End') next = tabs.length - 1;
  if (next !== undefined) { event.preventDefault(); setTour(tabs[next].dataset.tour, true); }
});
const concepts = {
  engineering: ['A map of your understanding','Concepts connect across tasks. This sample profile illustrates the evidence behind each area.'],
  backend: ['Backend development','Sample: design decisions connect caching, API behavior, and implementation trade-offs.'],
  databases: ['Databases','Sample: query and indexing decisions are tracked as separate concepts, with their own evidence.'],
  architecture: ['Architecture','Sample: reasoning about constraints matters alongside arriving at the right answer.'],
  reliability: ['Reliability','Sample: failure modes, retry limits, and safe defaults connect to reliable system design.'],
  caching: ['Caching · still exploring','Sample evidence: a correct answer after a concept explanation is learning exposure, not independent mastery.'],
  apis: ['API design · practiced','Sample evidence: independent choices across different tasks give more confidence than repeating one answer.'],
  indexing: ['Indexing · building confidence','Sample evidence: choosing an index with help stays marked as assisted. A fresh unaided question is the next step.'],
  queries: ['Queries · room to grow','Sample evidence: a recorded misconception remains visible until later answers show it has been resolved.'],
  tradeoffs: ['Trade-offs · making connections','Sample evidence: explaining why a design fits the task helps show your understanding.'],
  retries: ['Retries · still exploring','Sample evidence: AI-resolved decisions receive no personal mastery credit.']
};
$$('[data-concept]').forEach(button => button.addEventListener('click', () => {
  const [title, body] = concepts[button.dataset.concept];
  $$('[data-concept]').forEach(b => b.setAttribute('aria-pressed', String(b === button)));
  $('#graph-detail').innerHTML = `<span class="detail-dot"></span><div><b>${title}</b><p>${body}</p></div>${icon('pointer')}`;
}));
const toolkit = [
  ['Claude Code','coding','✳','Bring your Claude Code CLI into a persistent agent workspace.','Coding CLI'],
  ['Codex','coding','⌘','Give your Codex agent a role, project memory, and its own tasks.','Coding CLI'],
  ['Cursor','coding','◈','Use Cursor’s agent CLI as part of your coding team.','Coding CLI'],
  ['OpenCode & omp','coding','>_','Work with supported CLI backends, side by side.','Coding CLIs'],
  ['Classroom','learning','book','Task-specific design decisions, useful examples, and feedback.','Learning capability'],
  ['Skill graph','learning','graph','See concepts, confidence, and the evidence behind progress.','Learning capability'],
  ['Voice & sketches','learning','mic','Bring editable speech transcripts and design documents into learning.','Learning capability'],
  ['Multilingual coaching','learning','globe','Explore concepts in English and ten Indian languages.','Learning capability'],
  ['MCP tools & skills','connections','layers','Give agents the tools and reusable instructions their work needs.','Workspace connection'],
  ['GitHub workflows','connections','branch','Separate branches, reviews, and pull requests for coding work.','Workspace connection'],
  ['Schedules & feeds','connections','clock','Start recurring work and follow the changes you care about.','Workspace connection'],
  ['Pages & notes','connections','file','Keep findings, project knowledge, and useful context close by.','Workspace capability']
];
let marketFilter = 'all';
function renderToolkit() {
  const term = $('#toolkit-search').value.trim().toLowerCase();
  const results = toolkit.filter(item => (marketFilter === 'all' || item[1] === marketFilter) && `${item[0]} ${item[3]} ${item[4]}`.toLowerCase().includes(term));
  $('#market-grid').innerHTML = results.length ? results.map(([title,category,mark,body,type]) => `<article class="market-card"><div class="market-icon">${paths[mark] ? icon(mark) : esc(mark)}</div><div><h3>${title}</h3><p>${body}</p><small>${type}</small></div></article>`).join('') : '<p class="no-results">No capabilities match that search. Try another word or category.</p>';
}
$$('[data-filter]').forEach(button => button.addEventListener('click', () => { marketFilter = button.dataset.filter; $$('[data-filter]').forEach(b => b.setAttribute('aria-pressed', String(b === button))); renderToolkit(); }));
$('#toolkit-search').addEventListener('input', renderToolkit);
renderToolkit();
$('.play-film').addEventListener('click', () => {
  $('#video-card').innerHTML = '<iframe src="https://www.youtube-nocookie.com/embed/zZN5kBWGkuk?autoplay=1&rel=0" title="Kalo product walkthrough" allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share" allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>';
  $('#video-card iframe').focus();
});

document.addEventListener('click', event => {
  const trigger = event.target.closest('[data-open-demo]');
  if (!trigger) return;
  const learning = trigger.id === 'result-action' || trigger.closest('.hero-lesson');
  window.location.href = learning ? `demo.html?view=classroom&deadline=${hours[Number($('#deadline').value)]}&profile=${activeProfile}&risk=${highRisk?1:0}` : 'demo.html';
});
