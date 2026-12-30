"""Exercise the shipped Studio event handlers in Node with an in-memory DOM and API fixtures."""

from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'Node is required to exercise Studio UI events')
class StudioUiRoundTwo(unittest.TestCase):
    def test_project_selection_async_replies_versions_and_export(self):
        process = subprocess.run(
            [NODE, '--input-type=commonjs'], cwd=ROOT, input=SCRIPT,
            capture_output=True, encoding='utf-8', timeout=30, check=False,
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertIn('all event assertions passed', process.stdout)


# Only the DOM methods used by these handlers are needed. No browser, network or solver.
SCRIPT = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const root = './src/planarmag/studio/static/';
const index = fs.readFileSync(root + 'index.html', 'utf8');
const demo = require('./projects/V1-STUDIO-DEMO/project.json');
const tick = () => new Promise(resolve => setImmediate(resolve));

class Element {
  constructor(tag, text = '') {
    this.tag = tag;
    this.content = text;
    this.childNodes = [];
    this.dataset = {};
    this.style = {};
    this.events = {};
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  get firstChild() { return this.childNodes[0]; }
  get textContent() { return this.content + this.childNodes.map(c => c.textContent).join(''); }
  set textContent(value) { this.content = String(value); this.childNodes = []; }
  setAttribute(name, value) { this[name] = value; }
  appendChild(node) { this.childNodes.push(node); return node; }
  removeChild(node) { this.childNodes.splice(this.childNodes.indexOf(node), 1); }
  addEventListener(name, fn) { this.events[name] = fn; }
  scrollIntoView() {}
  find(predicate) {
    if (predicate(this)) return this;
    for (const child of this.childNodes) {
      const match = child.find(predicate);
      if (match) return match;
    }
  }
  async fire(name = 'click') {
    assert(!this.disabled, this.id + ' disabled');
    assert(this.events[name], this.id + ' missing ' + name);
    await this.events[name]();
    await tick();
  }
}
const elements = new Element('body');
for (const match of index.matchAll(/<([a-z]+) [^>]*?\bid="([^"]+)"[^>]*>/g)) {
  const element = elements.appendChild(new Element(match[1]));
  element.id = match[2];
  element.value = match[0].match(/value="([^"]*)"/)?.[1] || '';
}
const byId = id => elements.find(e => e.id === id);
const point = id => elements.find(e => e['data-candidate'] === id);
const button = id => byId(id).fire();
async function edit(id, value) {
  const field = byId('pf-' + id);
  field.value = String(value);
  await field.fire('change');
}
Object.assign(global, {
  Node: Element, window: new Element('window'), location: { hash: '' }, history: { replaceState() {} },
  document: {
    createElement: tag => new Element(tag), createElementNS: (ns, tag) => new Element(tag),
    createTextNode: text => new Element('text', text), getElementById: byId,
    querySelector: selector => {
      const [id, tag] = selector.slice(1).split(' ');
      return tag ? byId(id).find(e => e.tag === tag) : byId(id);
    }, querySelectorAll: () => []
  }
});
for (const [id, value] of Object.entries({ 'opt-algorithm':'nsga2', 'opt-evaluator':'studio',
  'femm-model':'winding', 'kicad-mode':'winding', 'maxwell-stage':'B' })) byId(id).value = value;

// Deliberately different project snapshots share the baseline project ID.
function candidate(id, count) {
  const project = structuredClone(demo);
  project.design_schema = 'PM-V1-R2';
  project.vias.primary_count = count;
  project.vias.count = 24;
  project.core.core_id = 'test-core-' + count;
  project.test_metadata = { nested: [count] };
  return { id, feasible:true, project, geometry_hash:'geometry-' + id,
    metrics:{ primary_width_m:0.001, secondary_width_m:0.002, total_loss_w:count, temperature_rise_k:null },
    objectives:{ total_loss_w:count, volume_m3:1/count } };
}
const first = candidate('A', 5), second = candidate('B', 6);
const rejected = { ...candidate('X', 1), feasible:false };
const optimization = { candidates:[first, second, rejected], pareto:[first, second] };
const requests = [];
const last = path => requests.filter(r => r.path === path).at(-1).body;
const versions = [{ id:'v1', project:demo, changes:[] }];
let releaseOld;
let taskState = 'SUCCEEDED';
let mismatch = false;
global.fetch = async function (path, options) {
  const body = options.body && JSON.parse(options.body);
  requests.push({ path, body });
  let data = { ok:true };
  if (path === '/api/project') {
    data.project = body || demo;
    if (body) versions.unshift({ id:'v2', project:body, changes:[{ path:'metrics.total_loss_w', before:1, after:0.5 }] });
  }
  if (path === '/api/versions') data.versions = versions;
  if (path === '/api/optimize') data = optimization;
  if (path === '/api/auto-design') data = { job:{ id:'sim', status:'PENDING', result:null } };
  if (path === '/api/jobs/sim') data = { job:{ id:'sim', status:taskState, result:{
    optimization, archive:'example/archive', status:'PARTIAL', solver:[{ id:'A', status:'UNVERIFIED' }], reranked:[]
  } } };
  if (path === '/api/design/all') {
    if (body.project.core.core_id === first.project.core.core_id) await new Promise(resolve => { releaseOld = resolve; });
    const hash = body.project.core.core_id === second.project.core.core_id ? second.geometry_hash : first.geometry_hash;
    data.geometry = { ok:true, status:'OK', geometry_hash:hash, geometry:{ layers:[] },
      previews:{inline:{layers_top_svg:'<svg></svg>'}} };
    data.losses = { status:'SAMPLE', summary:{ marker:body.project.core.core_id, geometry_hash:mismatch ? 'old' : hash } };
  }
  if (path === '/api/jobs') data.job = { id:'j', status:'PENDING' };
  if (path === '/api/export/kicad') data = { status:'PARTIAL', files:{ board:'example.kicad_pcb' },
    readback:{ nets:['P','S'], via_count:30, board_thickness_nm:1020000, unconnected:0 } };
  return { ok:true, text:async () => JSON.stringify(data) };
};

async function run() {
  require(root + 'app.js');
  await tick();
  await edit('winding-primary_turns', 8);
  await edit('winding-secondary_turns', 2);
  await edit('winding-sequence', 'psps');
  await edit('winding-foil_thickness_m', 105);
  await edit('pcb_geometry-clamp_track_width', 'false');
  await edit('winding-secondary_current_rms_a', 8);
  await edit('vias-primary_count', 6);
  await edit('vias-feed_width_m', 1.25);
  await edit('constraints-via_peak_j_proxy_limit_a_mm2', 20);
  await edit('constraints-via_peak_j_proxy_limit_a_mm2', '');
  assert.equal(byId('pf-vias-feed_width_m').value, '1.25');
  await edit('vias-feed_position', 'end');
  await edit('frequency_hz', 400000);
  await button('btn-optimize');
  const input = last('/api/optimize').project;
  assert.equal(input.switching_frequency_hz, 400000);
  assert.equal(input.winding.primary_turns_total, 8);
  assert.equal(input.winding.secondary_turns_total, 2);
  assert.equal(input.winding.windings.P.turns_per_layer, 4);
  assert.equal(input.winding.windings.S.turns_per_layer, 2);
  assert.equal(input.winding.layer_sequence, 'PSPS');
  assert.equal(input.winding.layer_currents_a.S1, 4);
  assert.equal(input.winding.current_direction.S2, -1);
  assert(Math.abs(input.vias.length_m - 0.00102) < 1e-12);
  assert.equal(input.vias.primary_count, 6);
  assert.equal(input.vias.feed_width_m, 0.00125);
  assert.equal(input.vias.feed_position, 'end');
  assert.equal(input.pcb_geometry.clamp_track_width, false);
  assert(!requests.some(r => r.path === '/api/auto-design'));
  await point('X').fire();
  assert.equal(requests.filter(r => r.path === '/api/design/all').length, 0);
  await point('A').fire();
  assert.deepEqual(last('/api/design/all').project, first.project);
  await button('btn-compare-candidate');
  await point('B').fire();
  releaseOld();
  await tick();
  assert.match(byId('result-losses').textContent, /test-core-6/);
  assert.doesNotMatch(byId('result-losses').textContent, /test-core-5/);
  assert.match(byId('global-banner').textContent, /几何哈希一致/);
  assert(!requests.some(r => r.path.startsWith('/api/geometry/preview')));
  assert.match(byId('pareto-detail').textContent, /箔宽已适配/);
  await button('btn-compare-candidate');
  assert.match(byId('candidate-comparison').textContent, /test-core-5/);
  assert.match(byId('candidate-comparison').textContent, /test-core-6/);
  await button('btn-export-report');
  await button('btn-export-kicad');
  assert.deepEqual(last('/api/export/report').project, second.project);
  assert.deepEqual(last('/api/export/kicad'), { project:second.project, mode:'winding' });
  assert.doesNotMatch(byId('result-kicad').textContent, /VIA_GROUP/);
  assert.match(byId('result-kicad').textContent, /KiCad 原生回读/);
  assert.match(byId('result-kicad').textContent, /1\.02/);
  mismatch = true;
  await button('btn-apply-candidate');
  assert.match(byId('global-banner').textContent, /损耗与 PCB 几何哈希不一致/);
  mismatch = false;
  await button('btn-apply-candidate');
  assert.match(byId('global-banner').textContent, /几何哈希一致/);
  for (const solver of ['femm', 'maxwell', 'plecs']) {
    await button('btn-' + solver + '-submit');
    const parameters = last('/api/jobs').params;
    assert.deepEqual(parameters.project, second.project);
    assert.equal(parameters.allow_live, false);
    if (solver === 'femm') assert.equal(parameters.options.ac_mode, 'winding');
  }
  await button('btn-save-project');
  assert.deepEqual(last('/api/project'), second.project);
  assert.match(byId('version-changes').textContent, /metrics.total_loss_w/);
  byId('version-select').selectedIndex = 1;
  await button('btn-load-version');
  assert.deepEqual(last('/api/design/all').project, demo);
  await byId('active-design').find(node => node.tag === 'button').fire();
  assert.equal(byId('pf-core-core_id').value, second.project.core.core_id);
  await button('btn-auto-design');
  assert.equal(last('/api/auto-design').execute, true);
  assert.match(byId('auto-design-result').textContent, /example\/archive/);
  assert.match(byId('auto-design-result').textContent, /UNVERIFIED/);
  taskState = 'BLOCKED';
  await button('btn-auto-optimize');
  assert.match(byId('auto-design-status').textContent, /BLOCKED/);
  assert.equal(byId('auto-design-result').textContent, '');
  assert.equal(requests.filter(r => r.path === '/api/auto-design').length, 2);
  console.log('all event assertions passed');
}
run().catch(error => { console.error(error); process.exitCode = 1; });
"""
