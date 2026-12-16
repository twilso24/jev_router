// Run with node --test tests/panel_edits.cjs from the repository root.
const test = require('node:test');
const assert = require('node:assert/strict');
const html = require('node:fs').readFileSync('webui/jev-router-panel.html', 'utf8');
function fixture() {
  const box = {rows: [], appendChild(row) { this.rows.push(row); }, set textContent(v) { this.rows = []; }};
  const el = () => ({children: [], appendChild(n) { this.children.push(n); }, querySelector() { return null; },
    classList: {toggle(k,v) {this[k]=v;}, remove(k) {this[k]=false;}}});
  const q = sel => sel === '.jev-presets-list' ? box : sel.includes('edited') ? box.rows.find(r=>r.classList.edited) : null;
  const status = {};
  const pending = [];
  const api = () => new Promise(resolve => pending.push(resolve));
  const code = html.slice(html.indexOf('let lastPresetsSig'), html.indexOf('// Single applyAuto'));
  const handlers = Function('q','el','callJsonApi','document','setTimeout',code+';return {loadPresets,renderPresets}')(
    s=>s==='.jev-preset-status'?status:q(s),el,api,{activeElement:null},()=>{});
  handlers.renderPresets([{name:'A',description:'old'}]);
  const row = box.rows[0], input = row.children[1];
  const edit = value => {input.value=value;input.oninput();};
  return {box,row,input,pending,edit,...handlers};
}
test('a delayed list cannot replace a blurred draft', async () => {
  const x=fixture(), read=x.loadPresets();
  x.edit('draft');
  x.pending.shift()({ok:true,presets:[{name:'A',description:'remote'}]});
  await read;
  assert.equal(x.box.rows[0].children[1].value,'draft');
});
test('save acknowledges only the submitted version', async () => {
  const x=fixture(); x.edit('submitted');
  const save=x.row.children.at(-1).onclick(); x.edit('newer');
  x.pending.shift()({ok:true}); await save;
  assert.equal(x.row.classList.edited,true);
  x.edit('submitted'); assert.equal(x.row.classList.edited,false);
});
test('a read started before save cannot roll back the saved description', async () => {
  const x = fixture();
  const read = x.loadPresets();
  x.edit('saved');
  const save = x.row.children.at(-1).onclick();
  x.pending.pop()({ok:true});
  await save;
  x.pending.shift()({ok:true,presets:[{name:'A',description:'old'}]});
  await read;
  assert.equal(x.box.rows[0].children[1].value,'saved');
});
test('a failed list preserves the last good rows', async () => {
  const x = fixture();
  const read = x.loadPresets();
  x.pending.shift()({ok:false});
  await read;
  assert.equal(x.box.rows[0],x.row);
});
