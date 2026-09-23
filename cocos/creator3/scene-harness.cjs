const fs=require('node:fs');
const vm=require('node:vm');
const ts=require('typescript');
function sceneHarness() {
  class Node {
    children = []; layer = 0;
    constructor(name) { this.name = name; }
    addChild(n) { this.children.push(n); n.parent = this; }
    addComponent() { return {setContentSize(){},circle(){},fill(){}}; }
    destroyAllChildren() { this.children = []; }
    removeFromParent() { this.parent.children.splice(this.parent.children.indexOf(this), 1); }
    destroy() { this.destroyed = true; }
    setPosition(...values) { this.position = values; }
  }
  const exports = {};
  const cc = { Node, Color: class {}, director: {root: {pipeline: {}}}, game: {frameRate:60}, view: {getDesignResolutionSize: () => ({width:960,height:640})} };
  vm.runInNewContext(ts.transpileModule(fs.readFileSync(require('node:path').join(__dirname,'assets/scripts/PerfScene.ts'),'utf8'), {
    compilerOptions: {module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2019}}).outputText,
    {exports, performance: {now:()=>0}, require: n => n==='cc' ? cc : require('./build/tests/PerfProfile')});
  const scene = new exports.PerfScene(new Node('root'));
  const p = JSON.parse(fs.readFileSync(require('node:path').join(__dirname,'../configs/standalone-default.json')));
  return {scene,p};
}

module.exports={sceneHarness};
