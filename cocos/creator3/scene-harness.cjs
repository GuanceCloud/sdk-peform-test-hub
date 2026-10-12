const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');
function sceneHarness(options = {}) {
  const path = require('node:path');
  const project = options.projectRoot || __dirname;
  const scripts = options.scriptsDirectory || path.join(project, 'assets/scripts');
  class Node {
    children = []; layer = 0; active = true; components = new Map();
    constructor(name) { this.name = name; }
    addChild(n) { this.children.push(n); n.parent = this; }
    addComponent(Type) { const component = {node:this,setContentSize(){},circle(){},fill(){},rect(){},moveTo(){},lineTo(){},close(){},stroke(){}}; this.components.set(Type,component); return component; }
    getComponent(Type) { return this.components.get(Type); }
    destroyAllChildren() { this.children = []; }
    removeFromParent() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
    destroy() { this.destroyed = true; }
    setPosition(...values) { this.position = values; }
  }
  const exports = {};
  const cc = { Node, UITransform: class {}, Graphics: class {}, Label: class { static Overflow={SHRINK:1}; static HorizontalAlign={CENTER:1}; static VerticalAlign={CENTER:1}; }, Color: class {}, director: {root: {pipeline: {}}}, game: {frameRate:60}, view: {getDesignResolutionSize: () => ({width:960,height:640})} };
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(path.join(scripts,'PerfScene.ts'),'utf8'), {
    compilerOptions: {module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2019}}).outputText,
    {exports, performance: {now:()=>0}, require: n => (n==='cc' || n==='../Creator2Engine') ? cc :
      require(path.join(project,'build/tests',n==='./GameSimulation' ? 'GameSimulation' : 'PerfProfile'))});
  const scene = new exports.PerfScene(Object.assign(new Node('root'),{layer:33554432}));
  const p = JSON.parse(fs.readFileSync(require('node:path').join(__dirname,'../../tools/perf/fixtures/cocos-legacy-profile.json')));
  return {scene,p};
}

module.exports={sceneHarness};
