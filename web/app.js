'use strict';
const $ = id => document.getElementById(id);
// Builds elements with text nodes only, so text from documents can never run as code.
function h(tag, props, ...kids) {
  const [t, c] = tag.split('.'); const e = document.createElement(t || 'div'); if (c) e.className = tag.split('.').slice(1).join(' ');
  for (const [k, v] of Object.entries(props || {})) { if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (k in e && k !== 'list') e[k] = v; else e.setAttribute(k, v); }
  e.append(...kids.flat(9).filter(x => x !== null && x !== undefined && x !== false).map(x => x instanceof Node ? x : String(x))); return e;
}
let me = {}, tab = 'Batches', timer, seq = 0;
async function api(path, opt = {}) {
  const headers = {'X-Requested-With': 'cgs'}; if (me.dev) headers['X-CGS-User'] = me.user;
  if (opt.json) { headers['Content-Type'] = 'application/json'; opt = {method: 'POST', body: JSON.stringify(opt.json)}; }
  let r; try { r = await fetch('/api' + path, {...opt, headers}); } catch { throw Error('The server cannot be reached.'); }
  const d = await r.json().catch(() => ({})); if (!r.ok) throw Error(typeof d.detail === 'string' ? d.detail : 'Request failed (' + r.status + ').'); return d;
}
function say(text, bad) { $('note').replaceChildren(text ? h('div' + (bad ? '.bad' : ''), {}, text) : ''); if (text && !bad) setTimeout(() => { if ($('note').textContent === text) say(''); }, 6000); }
const run = f => async ev => { const b = ev && ev.currentTarget, btn = b && b.tagName === 'BUTTON' ? b : null; if (btn) btn.disabled = true; say(''); try { await f(ev); } catch (e) { say(e.message, true); } finally { if (btn) btn.disabled = false; } };
const words = s => s.replaceAll('_', ' '), cap = s => s[0].toUpperCase() + s.slice(1), date = s => new Date(s).toLocaleString();
const fmt = v => v === null ? 'No value' : Number(v).toLocaleString();
const val = c => (c.value_num !== null && c.value_num !== undefined ? fmt(c.value_num) : c.value) + (c.unit ? ' ' + c.unit : '');
const quotes = s => s.slice(0, 4).map(x => h('blockquote', {}, '"' + x.quote + '"', h('br'), x.file + ', ' + x.where));
const table = (heads, rows) => h('div.wrap', {}, h('table', {}, h('thead', {}, h('tr', {}, heads.map(x => h('th', {scope: 'col'}, x)))), h('tbody', {}, rows.map(r => h('tr', {}, r.map(c => h('td', {}, c)))))));

const pages = {
  async Batches() {
    const [list, llms] = await Promise.all([api('/batches'), api('/models')]), unset = llms.filter(m => !m.set && !m.optional).map(m => m.role), today = new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 10);
    const form = h('form.panel', {onsubmit: run(async e => { e.preventDefault(); const b = form.querySelector('button.main'); b.disabled = true;
      try { await api('/batches', {method: 'POST', body: (() => { const d = new FormData(form); d.set('learn_first', form.elements.learn_first.checked); return d; })()}); say('Uploaded. Processing starts in a few seconds.'); await show(); } finally { b.disabled = false; } })},
      h('h2', {}, 'Upload a batch'), h('p.soft.small', {}, 'Word, PDF, Excel, CSV, JSON, YAML, XML, text or pictures. Credentials are masked before anything is stored, and the original files are then deleted.'),
      h('div.row', {}, h('label', {}, 'Batch name', h('input', {name: 'name', required: true, maxLength: 200})), h('label', {}, 'Node type', h('input', {name: 'nf_type', placeholder: 'PCRF', size: 8})),
        h('label', {}, 'Vendor', h('input', {name: 'vendor', size: 10})), h('label', {}, 'Documents describe the network on', h('input', {name: 'as_of', type: 'date', required: true, value: today, max: today})),
        h('label', {}, 'Files', h('input', {name: 'files', type: 'file', multiple: true, required: true, accept: '.docx,.pdf,.xlsx,.csv,.json,.yaml,.yml,.xml,.txt,.md,.cfg,.conf,.log,.png,.jpg,.jpeg,.tif,.tiff'})), h('label.check', {}, h('input', {name: 'learn_first', type: 'checkbox', checked: true, value: 'true'}), ' Let CGS suggest new taxonomy and ontology from these files first'), h('button.main', {disabled: unset.length > 0}, 'Upload')),
      unset.length > 0 && h('p', {style: 'margin:14px 0 0'}, h('span.tag.warn', {}, 'Models needed'), ' Set the ' + unset.join(', ') + ' model first. ', h('button.link', {type: 'button', onclick: run(() => go('Settings'))}, 'Open Settings')));
    if (list.some(b => ['queued', 'running'].includes(b.status))) timer = setTimeout(refresh, 4000);
    return {form, body: list.length ? list.map(b => h('section.panel', {},
      h('div.row', {style: 'align-items:center'}, h('h2', {style: 'margin:0'}, b.name), h('span.tag' + (b.status === 'failed' ? '.bad' : b.status === 'done' ? '' : '.warn'), {}, {waiting: 'Needs approval', queued: 'Waiting', running: 'Working', done: 'Done', failed: 'Stopped'}[b.status]), h('span.soft.small', {}, b.uploaded_by + ', ' + date(b.created_at))),
      h('p', {}, b.stage, b.error && h('span', {style: 'color:var(--bad)'}, ': ' + b.error)),
      h('p.num', {}, b.published + ' facts published, ' + b.questions + ' questions open' + (b.stats.facts_dropped ? ', ' + b.stats.facts_dropped + ' dropped by checks' : '')),
      h('ul.small', {}, b.files.map(f => h('li', {}, f.name, f.status === 'failed' && [' ', h('span.tag.bad', {}, 'Not read')], f.status === 'duplicate' && [' ', h('span.tag.warn', {}, 'Skipped')], f.masked ? ', ' + f.masked + ' credentials masked' : '', f.note ? '. ' + f.note : ''))),
      b.status === 'failed' && h('button', {onclick: run(async () => { await api('/batches/' + b.id + '/retry', {json: {}}); await show(); })}, 'Try again'),
      h('div.row', {}, b.questions > 0 && h('button', {onclick: run(() => go('Review'))}, 'Answer questions'), b.status === 'waiting' && h('button', {title: 'You can still approve the lists later', onclick: run(async () => { await api('/batches/' + b.id + '/skip', {json: {}}); await show(); })}, 'Read now without waiting'),
        b.status === 'done' && h('button', {onclick: run(async () => { await api('/batches/' + b.id + '/learn', {json: {}}); say('CGS is looking for new names and structure. Suggestions will appear in Review.'); await show(); })}, 'Suggest taxonomy and ontology'), b.status === 'done' && b.outdated && h('button', {disabled: !isL1(), title: isL1() ? '' : (me.one_step ? 'Needs an admin' : 'Needs an L1 approver'), onclick: run(async () => { await api('/batches/' + b.id + '/again', {json: {}}); say('The batch will be read again with the current ontology.'); await show(); })}, 'Read again with what CGS knows now')))) : h('p.soft', {}, 'No batches yet. Upload 5 or 6 documents about one node type to begin.')};
  },
  async Review() {
    const list = await api('/review');
    return {intro: 'Questions the system could not settle alone. Answers are published straight away.', body: list.length ? list.map(question) : h('div.panel', {}, 'Nothing to review.')};
  },
  async Knowledge() {
    const [ents, tax, o, rel, lay, packs, notes] = await Promise.all(['/entities', '/taxonomy', '/ontology', '/releases', '/layouts', '/packs', '/notes'].map(p => api(p)));
    const kids = p => { const k = tax.filter(t => t.parent === p); return k.length ? h('ul', {}, k.map(t => h('li', {}, t.label, t.aliases.length ? h('span.soft.small', {}, ' also ' + t.aliases.join(', ')) : '', kids(t.id)))) : null; };
    const detail = h('div', {id: 'detail'}), classes = [...new Set(ents.map(e => e.class))];
    return {intro: 'Everything published so far. Ontology version ' + o.version + '.', body: [detail, h('div.cols', {},
      h('section.panel', {}, h('h2', {}, 'Items'), ents.length ? classes.map(c => [h('p.soft.small', {style: 'margin:8px 0 0'}, c), h('ul', {}, ents.filter(e => e.class === c).map(e => h('li', {}, h('button.link', {onclick: run(() => openItem(e.id))}, e.name), h('span.soft.small', {}, ' ' + e.facts))))]) : h('p.soft', {}, 'No published facts yet.')),
      h('section.panel', {}, h('h2', {}, 'Taxonomy'), kids(null), termForm(tax))),
      h('section.panel', {}, h('div.row', {style: 'justify-content:space-between'}, h('h2', {}, 'Ontology'), h('button', {onclick: run(saveOntology)}, 'Download YAML')),
        table(['Class', 'Meaning'], Object.entries(o.classes).sort((a, b) => a[0].localeCompare(b[0])).map(([n, c]) => [[h('span', {style: 'white-space:nowrap'}, n), c.parent && h('div.soft.small', {}, 'Kind of ' + c.parent)], [c.description, c.synonyms && h('div.soft.small', {}, 'Also ' + c.synonyms.join(', '))]])), h('br'),
        table(['Relation or attribute', 'From', 'To', 'Rules'], [...Object.entries(o.relations).map(([n, r]) => [words(n), r.domain, r.range, rules(r)]), ...Object.entries(o.attributes).map(([n, r]) => [words(n), r.domain, r.type + (r.unit ? ' (' + r.unit + ')' : ''), rules(r)])]), ontologyForm(o, packs)),
      draftForm(), lay.length > 0 && h('section.panel', {}, h('h2', {}, 'Table layouts'), h('p.soft.small', {}, 'How CGS reads each kind of table. Reading one again undoes its decision, removes the facts that came only from it, and asks you again using the current ontology.'),
        table(['First seen in', 'Each row is', 'Decision', 'Facts', ''], lay.map(l => [l.source, l.mapping.entity_class || 'Nothing that fits', {pending: 'Waiting', approved: 'Approved', rejected: 'Discarded', unused: 'Not used'}[l.status] + (l.ontology_version < o.version ? ', older ontology' : ''), l.facts, again(l.fingerprint, l.status === 'approved' && l.facts, true)]))),
      notesPanel(notes),
      o.parked.length > 0 && h('section.panel', {}, h('h2', {}, 'Waiting concepts'), h('p.soft.small', {}, 'Found in documents but not in the ontology. A concept is proposed when two documents mention it, or when you ask for it.'),
        table(['Concept', 'Meaning', 'Documents', ''], o.parked.map(p => [p.name, p.definition, p.documents, p.status === 'wanted' ? 'Will be proposed with the next batch' : h('button', {onclick: run(async () => { await api('/candidates/' + p.id + '/want', {json: {}}); await show(); })}, 'Propose it')]))),
      h('section.panel', {}, h('h2', {}, 'Releases'), rel.length ? table(['Release', 'Facts', 'Ontology', 'By', 'When'], rel.map(r => ['#' + r.id + (r.batch ? ' from ' + r.batch : ''), r.facts, 'v' + r.ontology_version, r.created_by, date(r.created_at)])) : h('p.soft', {}, 'None yet.'))]};
  },
  async Metrics() {
    const ms = await api('/metrics'), out = h('div'), m = h('select', {}, Object.entries(ms).map(([k, v]) => h('option', {value: k}, v.label))), by = h('select');
    const fill = () => by.replaceChildren(h('option', {value: ''}, 'Total only'), ...ms[m.value].by.map(d => h('option', {value: d}, cap(words(d))))), load = run(async () => out.replaceChildren(result(await api('/metrics/' + m.value + (by.value ? '?by=' + by.value : '')))));
    m.value = 'capacity_utilisation'; fill(); by.value = 'located_in'; m.onchange = () => { fill(); load(); }; by.onchange = load; await load();
    return {intro: 'Each metric has one approved definition, computed from published facts.', body: h('section.panel', {}, h('div.row', {}, h('label', {}, 'Metric', m), h('label', {}, 'Split by', by)), h('br'), out)};
  },
  async Ask() {
    const q = h('input', {required: true, maxLength: 1000, 'aria-label': 'Question', style: 'flex:1 1 300px', placeholder: 'What is the capacity utilisation by circle?'}), out = h('div');
    return {intro: 'Answers come only from published facts and uploaded documents, always with sources.', body: [h('form.row.panel', {onsubmit: run(async e => { e.preventDefault(); out.replaceChildren(h('p.soft', {}, 'Looking. This can take a minute on CPU.'));
      try { out.replaceChildren(reply(await api('/ask', {json: {question: q.value}}))); } catch (x) { out.replaceChildren(); throw x; } })}, q, h('button.main', {}, 'Ask')), out]};
  }};
pages.Settings = async () => {
  const list = await api('/models'), admin = me.roles.includes('admin');
  return {intro: admin ? 'Where each model runs. Changes apply to the next request, with no restart.' : 'Where each model runs. Only an admin can change this.', body: list.map(m => modelForm(m, admin))};
};
function modelForm(m, admin) {
  const off = {disabled: !admin}, out = h('div', {role: 'status', style: 'margin-top:12px'}), names = h('datalist', {id: 'names-' + m.role});
  const f = {url: h('input', {value: m.url || '', placeholder: 'http://qwen.models.svc:8000/v1', required: true, style: 'width:100%', ...off}), name: h('input', {value: m.name || '', required: true, list: 'names-' + m.role, autocomplete: 'off', style: 'width:100%', ...off}),
    context: h('input', {type: 'number', value: m.context || '', required: true, min: 2000, ...off}), parallel: h('input', {type: 'number', value: m.parallel || 4, min: 1, max: 64, ...off}),
    key: h('input', {type: 'password', autocomplete: 'new-password', placeholder: m.has_key ? 'Saved. Leave blank to keep' : 'Only if the server needs one', ...off}), no_thinking: h('input', {type: 'checkbox', checked: !!m.no_thinking, ...off}), clear_key: h('input', {type: 'checkbox', ...off})};
  const body = () => Object.fromEntries(Object.entries(f).map(([k, e]) => [k, e.type === 'checkbox' ? e.checked : e.value]));
  const show1 = (ok, text) => out.replaceChildren(h('span.tag' + (ok ? '' : '.bad'), {}, ok ? 'OK' : 'Problem'), ' ' + text);
  const act = (wait, fn) => run(async () => { out.replaceChildren(h('span.soft', {}, wait)); try { await fn(); } catch (e) { show1(false, e.message); } });
  const find = act('Asking the server.', async () => { const r = await api('/models/' + m.role + '/find', {json: body()}); f.url.value = r.url; names.replaceChildren(...r.models.map(x => h('option', {value: x.name})));
    const hit = r.models.find(x => x.name === f.name.value) || (r.models.length === 1 ? r.models[0] : null); if (hit) { f.name.value = hit.name; if (hit.context) f.context.value = hit.context; if (/qwen3/i.test(hit.name)) f.no_thinking.checked = true; }
    show1(r.models.length > 0, r.models.length ? 'This server offers: ' + r.models.map(x => x.name + (x.context ? ' (context ' + x.context.toLocaleString() + ')' : '')).join(', ') + '. Test it, then save.' : 'The server answered but offers no models.'); });
  const test = act('Testing. This can take a minute on CPU.', async () => { const r = await api('/models/' + m.role + '/test', {json: body()}); show1(r.ok, r.message); });
  const form = h('form.panel', {onsubmit: run(async e => { e.preventDefault(); await api('/models/' + m.role, {json: body()}); say('Saved the ' + m.role + ' model.'); await show(); })},
    h('div.row', {style: 'align-items:center'}, h('h2', {style: 'margin:0'}, cap(m.role)), h('span.tag' + (m.set ? '' : '.warn'), {}, m.set ? 'Set' : m.optional ? 'Optional' : 'Not set')), h('p.soft.small', {}, m.about),
    h('div.cols', {}, h('label', {}, 'Address', f.url), h('label', {}, 'Model name', f.name, names)), h('div.row', {style: 'margin-top:12px'}, h('label', {}, 'Context length (max model len)', f.context), h('label', {}, 'Parallel requests', f.parallel), h('label', {}, 'API key', f.key)),
    h('p.small', {style: 'margin:12px 0'}, h('label', {style: 'display:inline'}, f.no_thinking, ' Turn off thinking (use for Qwen3)'), m.has_key && h('label', {style: 'display:inline;margin-left:16px'}, f.clear_key, ' Remove the saved key')),
    admin && h('div.row', {}, h('button', {type: 'button', onclick: find}, 'Find models'), h('button', {type: 'button', onclick: test}, 'Test'), h('button.main', {}, 'Save')), out);
  return form;
}
const rules = r => [r.single && 'one at a time', r.over_time && 'changes over time', r.identifying && 'identifies the item'].filter(Boolean).join(', ');
function draftForm() {
  const text = h('textarea', {rows: 8, required: true, placeholder: 'taxonomy:\n  - term: ePDG\n    under: EPC'}), ask = h('textarea', {rows: 10, readOnly: true, hidden: true, 'aria-label': 'Instructions to copy'});
  return h('section.panel', {}, h('h2', {}, 'Use a draft from Copilot or another assistant'), h('p.soft.small', {}, 'CGS checks every name against the documents it has read, marks what it cannot find, and opens the result in Review. Nothing is added without approval. Use only an assistant your organisation allows for these documents.'),
    h('details', {}, h('summary', {}, 'Import a draft'), h('form', {onsubmit: run(async e => { e.preventDefault(); const r = await api('/draft', {json: {text: text.value}});
      say('Sent to Review: ' + r.terms + ' names and ' + r.changes + ' ontology items.' + (r.not_found ? ' ' + r.not_found + ' names were not found in your documents and are unticked.' : '') + (r.unfit ? ' ' + r.unfit + ' ontology items did not fit.' : '')); await show(); })},
      h('p.small', {style: 'margin:0'}, '1. Copy the instructions and give them to the assistant together with a few documents.'), h('button', {type: 'button', onclick: run(async () => { const r = await fetch('/api/draft/prompt', {headers: me.dev ? {'X-CGS-User': me.user} : {}}); if (!r.ok) throw Error('The instructions could not be loaded.'); ask.value = await r.text(); ask.hidden = false; ask.select(); try { await navigator.clipboard.writeText(ask.value); say('Instructions copied.'); } catch { say('Press Ctrl+C to copy the selected text.'); } })}, 'Copy instructions'), ask,
      field('2. Paste its answer here', text), h('button.main', {}, 'Check and send to Review'))));
}
const isL1 = () => me.roles.includes('l1');
function notesPanel(list) {
  const t = h('textarea', {rows: 3, maxLength: 1500, required: true, 'aria-label': 'New note', placeholder: 'RHOSP means Red Hat OpenStack Platform. In our LLDs, "ODD" files describe one site each.'});
  return h('section.panel', {}, h('h2', {}, 'What people told CGS'), h('p.soft.small', {}, 'CGS gives a note to the models whenever one of its names appears in a document. A note explains; it is never the source of a fact.'),
    list.length > 0 && table(['Note', 'By', 'Used for', ''], list.map(n => [[n.text, n.about && h('div.soft.small', {}, 'About: ' + n.about)], n.by_user, n.used ? (n.keys.join(', ') || 'The question it was written on') : h('span.soft', {}, 'Not used'),
      h('button', {type: 'button', disabled: !isL1(), onclick: run(async () => { await api('/notes/' + n.id + '/use', {json: {use: !n.used}}); await show(); })}, n.used ? 'Stop using' : 'Use')])),
    isL1() && h('form', {style: 'margin-top:12px', onsubmit: run(async e => { e.preventDefault(); await api('/notes', {json: {text: t.value}}); say('Saved. CGS will use it from the next document on.'); await show(); })}, h('label', {}, 'Add a note', t), h('button.main', {style: 'margin-top:8px'}, 'Add note')));
}
const again = (fp, facts, ask) => h('button', {type: 'button', disabled: !isL1(), title: isL1() ? '' : (me.one_step ? 'Needs an admin' : 'Needs an L1 approver'), onclick: run(async () => {
  if (facts && !confirm('This removes ' + facts + ' published facts until the table is read and approved again. Continue?')) return;
  const text = ask ? prompt('Tell CGS what this table really is (optional):', '') : ''; if (text === null) return;
  await api('/layouts/' + fp + '/again', {json: {text}}); say('The table will be read again in a few seconds. New questions will appear in Review.'); await show(); })}, 'Read again');
const pickClass = (o, none) => h('select', {}, none && h('option', {value: ''}, none), Object.keys(o.classes).sort().map(c => h('option', {value: c}, c)));
const field = (text, e) => h('label', {}, text, e);
function termForm(tax) {
  const path = t => { const p = tax.find(x => x.id === t.parent); return (p ? path(p) + ' > ' : '') + t.label; };
  const parent = h('select', {}, h('option', {value: ''}, 'New top-level group'), tax.map(t => [path(t), t.id]).sort((a, b) => a[0].localeCompare(b[0])).map(([n, id]) => h('option', {value: id}, n)));
  const terms = h('textarea', {rows: 4, required: true, placeholder: 'ePDG | Evolved Packet Data Gateway\nAhmedabad | AMD, AHM'});
  if (tax.some(t => t.id === 'core')) parent.value = 'core';
  return h('details', {}, h('summary', {}, 'Add terms'), h('form', {onsubmit: run(async e => { e.preventDefault(); const r = await api('/taxonomy', {json: {parent: parent.value, terms: terms.value}}); say(r.applied ? 'Added to the taxonomy.' : (me.one_step ? 'Sent to an admin in Review.' : 'Sent to an L1 approver in Review.')); await show(); })},
    field('Belongs under', parent), field('One term per line. After a | you can give other names, separated by commas.', terms), h('button.main', {}, isL1() ? 'Add terms' : 'Send for approval')));
}
function ontologyForm(o, packs) {
  const names = [...Object.keys(o.classes), ...Object.keys(o.relations), ...Object.keys(o.attributes)].sort();
  const f = {kind: h('select', {}, [['class', 'Class: a type of thing'], ['relation', 'Relation: links two things'], ['attribute', 'Attribute: a value'], ['alias', 'Another name for something here']].map(([v, t]) => h('option', {value: v}, t))),
    name: h('input', {maxLength: 41}), definition: h('input', {maxLength: 400, placeholder: 'One sentence. The model reads this to recognise it'}), parent: pickClass(o, 'None'), domain: pickClass(o), range: pickClass(o), value_type: h('select', {}, h('option', {value: 'text'}, 'Text'), h('option', {value: 'number'}, 'Number')),
    unit: h('input', {maxLength: 30, size: 10}), alias_of: h('select', {}, names.map(n => h('option', {value: n}, n))), candidate: h('input', {maxLength: 100}), single: h('input', {type: 'checkbox'}), over_time: h('input', {type: 'checkbox'}), identifying: h('input', {type: 'checkbox'})};
  const L = {name: field('Name', f.name), definition: field('Meaning', f.definition), parent: field('Is a kind of', f.parent), domain: field('Belongs to class', f.domain), range: field('Points to class', f.range), value_type: field('Type', f.value_type), unit: field('Unit, for numbers', f.unit),
    alias_of: field('Existing name', f.alias_of), candidate: field('Other name used in documents', f.candidate), flags: h('div.small.checks', {}, h('label', {}, f.single, ' Only one value at a time'), h('label', {}, f.over_time, ' Changes over time, keep history'), h('label', {}, f.identifying, ' Two items sharing it are the same item'))};
  const uses = {class: ['name', 'definition', 'parent'], relation: ['name', 'definition', 'domain', 'range', 'flags'], attribute: ['name', 'definition', 'domain', 'value_type', 'unit', 'flags'], alias: ['alias_of', 'candidate']};
  const draw = () => { for (const [k, e] of Object.entries(L)) e.hidden = !uses[f.kind.value].includes(k); f.name.placeholder = f.kind.value === 'class' ? 'SoftwareProduct' : f.kind.value === 'relation' ? 'made_by' : 'product_version'; }; f.kind.onchange = draw; draw();
  const sent = async body => { const r = await api('/ontology', {json: body}); say((r.added === 1 ? '1 item' : r.added + ' items') + ' sent for ' + (me.one_step ? '' : r.level + ' ') + 'approval in Review.' + (r.skipped.length ? ' Already there: ' + r.skipped.length + '.' : '')); await show(); };
  const file = h('input', {type: 'file', accept: '.yaml,.yml'});
  return h('details', {}, h('summary', {}, 'Add to the ontology'), h('p.soft.small', {}, me.one_step ? 'An admin approves every addition in Review.' : 'Every addition needs L1 and L2 approval from two different people. If you are an L1 approver, proposing it counts as yours.'),
    h('form', {onsubmit: run(async e => { e.preventDefault(); const k = f.kind.value, v = Object.fromEntries(Object.entries(f).map(([n, x]) => [n, x.type === 'checkbox' ? x.checked : x.value])); await sent({change: {...v, action: k === 'alias' ? 'alias' : 'new', kind: k === 'alias' ? 'class' : k, name: k === 'alias' ? '' : v.name, candidate: k === 'alias' ? v.candidate : ''}}); })},
      field('What to add', f.kind), Object.values(L), h('button.main', {}, 'Send for approval')),
    h('h2', {style: 'margin-top:18px'}, 'Add many at once'), h('div.row', {}, packs.map(p => h('button', {type: 'button', onclick: run(() => sent({pack: p}))}, 'Propose the ' + p.toUpperCase() + ' starter set')), field('Or a YAML file, in the same form as the download', file),
      h('button', {type: 'button', onclick: run(async () => { if (!file.files[0]) throw Error('Choose a YAML file first.'); await sent({yaml: await file.files[0].text()}); })}, 'Propose file')));
}
async function saveOntology() { const r = await fetch('/api/ontology.yaml', {headers: me.dev ? {'X-CGS-User': me.user} : {}}); if (!r.ok) throw Error('Download failed.'); const a = h('a', {href: URL.createObjectURL(await r.blob()), download: 'ontology.yaml'}); a.click(); }
async function openItem(id) {
  const e = await api('/entities/' + id), link = (i, n) => i && i !== e.id ? h('button.link', {onclick: run(() => openItem(i))}, n) : n;
  $('detail').replaceChildren(h('section.panel', {}, h('h2.big', {}, e.name), h('p.soft', {}, e.class + (e.aliases.length ? ', also called ' + e.aliases.join(', ') : '')),
    table(['Fact', 'Since', 'Source'], e.facts.map(f => [[f.subject_id !== e.id ? [link(f.subject_id, f.subject), ' '] : '', words(f.predicate) + ' ', h('strong', {}, link(f.object_id, val(f)))], f.valid_from, quotes(f.sources)])),
    e.history.length > 0 && [h('h2', {style: 'margin-top:16px'}, 'Earlier values'), table(['Fact', 'From', 'Until'], e.history.map(f => [words(f.predicate) + ' ' + val(f), f.valid_from, f.valid_to]))]));
  $('detail').scrollIntoView({block: 'start'});
}
function result(r) {
  return h('div', {}, r.rows.length ? table([r.by ? cap(words(r.by)) : '', r.label, 'Nodes counted'], r.rows.map(x => [x.group, h('strong.num', {}, fmt(x.value) + (x.value === null ? '' : r.unit === '%' ? '%' : ' ' + r.unit)), x.nodes])) : h('p', {}, 'No published facts cover this yet.'),
    r.missing.length > 0 && h('p', {style: 'margin-top:12px'}, h('span.tag.warn', {}, 'Incomplete'), ' Not counted because a value is missing: ' + r.missing.join(', ')),
    r.sources.length > 0 && h('details', {style: 'margin-top:12px'}, h('summary', {}, r.sources.length + ' sources'), r.sources.map(s => quotes([s]))));
}
const reply = a => h('section.panel', {}, a.result ? [a.result.where && Object.keys(a.result.where).length > 0 && h('p.soft', {}, Object.entries(a.result.where).map(([k, v]) => cap(words(k)) + ': ' + v).join(', ')), result(a.result)] : a.facts && a.facts.length ? [h('h2', {}, a.entity.name), h('ul', {}, a.facts.map(f => h('li', {}, f.subject + ' ' + words(f.predicate) + ' ', h('strong', {}, val(f))))), quotes(a.sources)] : [h('p', {}, a.text), quotes(a.sources)]);

// ---- source pane: the stored section, with the quote marked ----
const sections = new Map();
const section = id => { if (!sections.has(id)) sections.set(id, api('/sections/' + id).catch(e => { sections.delete(id); throw e; })); return sections.get(id); };
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
function marked(text, s, isTable) {
  let from = 0, to = text.length;
  if (isTable) { const a = text.indexOf('[' + s.where + '] '); if (a >= 0) { from = a; to = text.indexOf('\n', a); if (to < 0) to = text.length; } }
  const m = new RegExp(s.quote.trim().split(/\s+/).map(esc).join('\\s+'), 'i').exec(text.slice(from, to));   // same rule as the server: spacing and capitals may differ
  const a = m ? from + m.index : from, b = m ? a + m[0].length : isTable && to > from ? to : from;
  return [text.slice(0, a), b > a ? h('mark', {}, text.slice(a, b)) : '', text.slice(b)];
}
const unique = list => [...new Map(list.filter(s => s.section).map(s => [s.section + s.where + s.quote, s])).values()];
const shots = new Map();
async function picture(id) { if (!shots.has(id)) { const r = await fetch('/api/sections/' + id + '/picture', {headers: me.dev ? {'X-CGS-User': me.user} : {}}); if (!r.ok) throw Error('The picture could not be loaded.'); shots.set(id, URL.createObjectURL(await r.blob())); } return shots.get(id); }
function sourcePane(list) {
  const frame = h('div.shot', {hidden: true, title: 'Click to enlarge'});
  let at = 0; const title = h('p.small', {style: 'margin:0'}), text = h('div.source', {tabIndex: 0, role: 'region', 'aria-label': 'Source text'}), count = h('span.small.soft');
  const open = async i => { at = (i + list.length) % list.length; const n = at, s = list[n]; title.replaceChildren(h('strong', {}, s.file), ', ' + s.where); count.textContent = (n + 1) + ' of ' + list.length;
    try { const x = await section(s.section); if (n !== at) return; text.replaceChildren(...marked(x.text, s, x.kind === 'table'));
      frame.replaceChildren(); frame.hidden = !x.picture; if (x.picture) { const im = h('img', {alt: x.summary || 'Picture from ' + s.file, src: await picture(s.section)}); if (n !== at) return; im.onclick = () => frame.classList.toggle('full'); frame.append(im, x.summary ? h('p.small.soft', {}, 'The model says: ' + x.summary) : ''); } const k = text.querySelector('mark'); text.scrollTop = k ? Math.max(0, k.offsetTop - text.offsetTop - 60) : 0; }
    catch (e) { text.replaceChildren(e.message); } };
  const pane = h('div.pane', {}, h('div.row', {style: 'justify-content:space-between;align-items:center;margin-bottom:8px'}, title, list.length > 1 && h('div.row', {style: 'gap:6px;align-items:center'}, count,
    h('button.step', {type: 'button', 'aria-label': 'Previous source', onclick: () => open(at - 1)}, 'Back'), h('button.step', {type: 'button', 'aria-label': 'Next source', onclick: () => open(at + 1)}, 'Next'))), frame, text);
  pane.open = s => { const i = list.findIndex(x => x.section === s.section && x.where === s.where && x.quote === s.quote); if (i >= 0) open(i); };
  new IntersectionObserver((e, o) => { if (e.some(x => x.isIntersecting)) { o.disconnect(); open(0); } }, {rootMargin: '300px'}).observe(pane);
  return pane;
}
function question(q) {
  const note = h('textarea', {rows: 2, maxLength: 1500, 'aria-label': 'Comment', placeholder: 'For example: ESC is a VNF manager product from Cisco, not a node.'});
  const all = unique([...(q.claims || []).flatMap(c => c.sources), ...(q.sides || []).flat().flatMap(c => c.sources), ...(q.sources || [])]), pane = all.length ? sourcePane(all) : null;
  const quotes = s => s.slice(0, 4).map(x => h('button.cite', {type: 'button', title: 'Show in source', onclick: ev => { ev.preventDefault(); pane.open(x); }}, '"' + x.quote + '"', h('br'), x.file + ', ' + x.where));
  const done = run2 => (accept, extra) => run(async () => { const r = await api('/review/' + q.id, {json: {accept, comment: note.value, ...(extra ? extra() : {})}}); say(r.published ? 'Saved. ' + r.published.facts + ' facts published in release ' + r.published.release + '.' : 'Saved.'); await show(); }), send = done();
  const mine = me.roles.includes(q.level.toLowerCase()), P = q.payload, btn = (text, accept, extra, main) => h('button' + (main ? '.main' : ''), {disabled: !mine, onclick: send(accept, extra)}, text);
  const fact = c => [h('div', {}, c.subject + ' ' + words(c.predicate) + ' ', h('strong', {}, val(c))), c.reason && q.kind === 'facts' && h('div.small', {style: 'color:var(--warn)'}, c.reason), quotes(c.sources)];
  let body, acts;
  if (q.kind === 'mapping') { const m = q.mapping; body = [h('p', {}, 'Each row is one ', h('strong', {}, m.entity_class), ', named by "' + m.name_column + '".', m.parent_relation ? ' The main node ' + words(m.parent_relation) + ' each one.' : ''),
      table(['Column', 'Becomes'], [...m.columns.map(c => [c.column, words(c.target) + (c.object_class ? ' (' + c.object_class + ')' : '')]), ...m.ignored.map(c => [c, h('span.soft', {}, 'Ignored')])]), h('p.soft.small', {style: 'margin-top:8px'}, 'Publishes ' + q.count + ' facts. Later files with the same layout need no review.')];
    acts = [btn('Yes, approve mapping', true, null, true), btn('No, discard', false), q.old_ontology && again(P.fingerprint)]; if (q.old_ontology) body.push(h('p.small', {}, h('span.tag.warn', {}, 'Ontology has changed'), ' Read the table again to use the new classes.')); }
  else if (q.kind === 'same_entity') { body = [h('p', {}, P.why), h('div.cols', {}, q.sides.map((s, i) => h('div', {}, h('h2', {}, P.names[i]), s.map(c => h('div.small', {}, words(c.predicate) + ' ', h('strong', {}, val(c)), quotes(c.sources.slice(0, 1)))))))]; acts = [btn('Same, merge them', true, null, true), btn('Different', false)]; }
  else if (q.kind === 'conflict') { body = h('div', {role: 'radiogroup', 'aria-label': q.question}, q.claims.map(c => h('label.pick', {style: 'color:inherit;font-size:15px'}, h('input', {type: 'radio', name: 'c' + q.id, value: c.id}), h('div', {}, fact(c), c.release_id && h('span.tag', {}, 'Published now')))));
    acts = [btn('Use the selected value', true, () => ({pick: Number((document.querySelector('[name=c' + q.id + ']:checked') || {}).value) || null}), true), btn('None is right', false)]; }
  else if (q.kind === 'facts') { body = [h('p.soft.small', {}, 'Untick anything that is wrong.'), q.claims.map(c => h('label.pick', {style: 'color:inherit;font-size:15px'}, h('input', {type: 'checkbox', checked: true, value: c.id, name: 'f' + q.id}), h('div', {}, fact(c))))];
    acts = [btn('Approve ticked facts', true, () => ({wrong: [...document.querySelectorAll('[name=f' + q.id + ']:not(:checked)')].map(x => Number(x.value))}), true), btn('All are wrong', false)]; }
  else if (q.kind === 'new_term') { const s = h('select', {'aria-label': 'Existing term'}, h('option', {value: ''}, 'Add as a new term'), q.options.map(o => h('option', {value: o.id}, 'Another name for ' + o.label))); body = h('p', {}, s); acts = [btn('Save', true, () => ({alias_of: s.value || null}), true), btn('Not a real term, discard its facts', false)]; }
  else if (q.kind === 'taxonomy') { body = [h('p', {}, 'Proposed by ' + P.by + (q.parent ? ', under ' + q.parent : '') + '.'), table(['Term', 'Other names'], P.terms.map(t => [t.label, t.aliases.join(', ')]))]; acts = [btn('Add them', true, null, true), btn('Reject', false)]; }
  else if (q.kind === 'learned_terms') { const boxes = P.terms.map((t, i) => h('input', {type: 'checkbox', checked: !t.unproven, 'data-i': i, 'aria-label': t.label})), groups = [...new Set(P.terms.map(t => t.under))];
    const kidsOf = i => P.terms.map((t, j) => j).filter(j => !P.terms[j].alias_of && !P.terms[j].parent && P.terms[j].under === P.terms[i].label);
    const follow = i => kidsOf(i).forEach(j => { boxes[j].checked = boxes[i].checked; follow(j); }); boxes.forEach((b, i) => { b.onchange = () => follow(i); });
    body = [h('p.soft.small', {}, 'Untick what is wrong. It will not be suggested again.'), groups.map(g => [h('h2', {style: 'margin-top:14px'}, g ? 'Under ' + g : 'New groups'), P.terms.map((t, i) => t.under === g && h('label.pick', {style: 'color:inherit;font-size:15px'}, boxes[i],
      h('div', {}, h('strong', {}, t.label), t.alias_of ? ' is another name for ' + t.under : t.aliases.length ? h('span.soft', {}, ' also ' + t.aliases.join(', ')) : '', t.quote && h('div.soft.small', {}, t.quote))))])];
    acts = [btn('Add the ticked names', true, () => ({skip: boxes.map((b, i) => b.checked ? -1 : i).filter(i => i >= 0)}), true), btn('Reject all', false)]; }
  else if (q.kind === 'ontology_set' && P.learned) { const boxes = P.changes.map((c, i) => h('input', {type: 'checkbox', checked: true, 'aria-label': c.name}));
    body = [h('p.soft.small', {}, 'Untick what is wrong. It will not be suggested again. Anything that depends on an unticked class is left out too.' + (q.l1_by ? ' L1 approved by ' + q.l1_by + '.' : '')), P.changes.map((c, i) => h('label.pick', {style: 'color:inherit;font-size:15px'}, boxes[i],
      h('div', {}, h('strong', {}, c.name), h('span.soft', {}, ' ' + (c.kind === 'class' ? 'class' + (c.parent ? ', kind of ' + c.parent : '') : c.kind + ', ' + c.domain + (c.kind === 'relation' ? ' to ' + c.range : ', ' + c.value_type + (c.unit ? ' in ' + c.unit : '')))), h('div', {}, c.definition), h('div.soft.small', {}, [rules(c), c.source && 'Needed for ' + c.source].filter(Boolean).join('. ')))))];
    acts = [btn('Approve the ticked items', true, () => ({skip: boxes.map((b, i) => b.checked ? -1 : i).filter(i => i >= 0)}), true), btn('Reject all', false)]; }
  else if (q.kind === 'ontology_set') { body = [h('p', {}, 'Proposed by ' + P.by + '.' + (q.l1_by ? ' L1 approved by ' + q.l1_by + '.' : '')), table(['Add', 'Meaning', 'Where it fits'], P.changes.map(c => c.action === 'alias' ? ['"' + c.candidate + '"', 'Another name', c.alias_of] :
      [[h('strong', {style: 'white-space:nowrap'}, c.name), h('div.soft.small', {}, cap(c.kind))], c.definition, c.kind === 'class' ? (c.parent ? 'Kind of ' + c.parent : '') : c.domain + (c.kind === 'relation' ? ' to ' + c.range : ', ' + c.value_type + (c.unit ? ' in ' + c.unit : '')) + (rules(c) ? '. ' + cap(rules(c)) : '')]))]; acts = [btn('Approve', true, null, true), btn('Reject', false)]; }
  else { body = [h('p', {}, P.definition), P.kind !== 'class' && P.action === 'new' && h('p', {}, 'From ' + P.domain + (P.range ? ' to ' + P.range : '')), h('p.soft.small', {}, 'Seen in ' + P.documents + ' documents. ' + P.reason), quotes(q.sources), q.l1_by && h('p.small', {}, 'L1 approved by ' + q.l1_by + '.')]; acts = [btn('Approve', true, null, true), btn('Reject', false)]; }
  return h('section.panel', {}, h('div.row', {style: 'justify-content:space-between;align-items:start'}, h('h2', {}, q.question), h('span.tag' + (mine ? '' : '.warn'), {}, me.one_step ? 'Admin approves' : q.level + ' approver')), h('div.split', {}, pane, h('div', {style: 'min-width:0'}, body, commentBox(q, note), h('div.row', {style: 'margin-top:14px'}, acts))));
}
function commentBox(q, note) {
  const canRetry = q.kind === 'mapping' || (['learned_terms', 'ontology_set'].includes(q.kind) && q.batch_id) || (q.kind === 'facts' && q.claims.some(c => c.method === 'model'));
  const send = again => run(async () => { await api('/review/' + q.id + '/comment', {json: {text: note.value, again}}); say(again ? 'CGS will try again with your comment. A new question will appear here.' : 'Comment saved.'); await show(); });
  return h('div.note', {}, q.comments.map(c => h('p.small', {}, h('strong', {}, c.by_user), ', ' + date(c.at) + ': ' + c.text, !c.used && h('span.soft', {}, ' (not used by CGS yet)'))),
    h('label', {}, 'Tell CGS what this really is (optional)', note), h('div.row', {style: 'margin-top:8px'}, canRetry && h('button', {type: 'button', disabled: !isL1(), title: isL1() ? '' : 'Needs an approver', onclick: send(true)}, 'Try again with this comment'), h('button', {type: 'button', onclick: send(false)}, 'Only save the comment')));
}
async function show() {
  clearTimeout(timer); const n = ++seq, page = await pages[tab](); if (n !== seq) return;
  $('nav').replaceChildren(...Object.keys(pages).map(t => h('button', {...(t === tab ? {'aria-current': 'page'} : {}), onclick: run(() => go(t))}, t)));
  $('main').className = tab === 'Review' ? 'wide' : ''; $('main').replaceChildren(h('h1', {}, tab), page.intro ? h('p.soft', {}, page.intro) : '', page.form || '', h('div', {id: 'list'}, page.body));
}
// Updates progress without clearing a half-filled upload form.
async function refresh() { if (tab !== 'Batches') return; try { const n = seq, p = await pages.Batches(); if (tab === 'Batches' && n === seq) $('list').replaceChildren(...[p.body].flat()); } catch (e) { say(e.message, true); timer = setTimeout(refresh, 8000); } }
async function go(t) { tab = t; await show(); window.scrollTo(0, 0); }
run(async () => {
  me = await (await fetch('/api/me', {headers: {}})).json();
  if (me.dev) { me.user = 'l1.approver'; const s = h('select', {'aria-label': 'Signed in as', onchange: run(async () => { me.user = s.value; me.roles = (await api('/me')).roles; await show(); })}, ['l1.approver', 'l2.approver', 'cgs.admin', 'engineer'].map(u => h('option', {}, u))); $('who').replaceChildren('Test mode, acting as ', s); me.roles = (await api('/me')).roles; }
  else $('who').textContent = me.user;
  await show();
})();
