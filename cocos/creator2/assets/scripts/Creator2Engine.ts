/** Engine bindings for the shared performance host, limited to Creator 2.4.9. */
import './RuntimeCompat';
export const _decorator = cc._decorator;
export const Camera = cc.Camera;
export type Camera = cc.Camera;
export const Canvas = cc.Canvas;
export const Color = cc.Color;
export const Component = cc.Component;
export const director = cc.director;
export const EditBox = cc.EditBox;
export type EditBox = cc.EditBox;
export type EventTouch = cc.Event.EventTouch;
export const Game = { EVENT_HIDE: cc.game.EVENT_HIDE };
export const Graphics = cc.Graphics;
export const JsonAsset = cc.JsonAsset;
export const Label = cc.Label;
export type Label = cc.Label;
export const Node = cc.Node;
export type Node = cc.Node;
export const resources = cc.resources;
export const Vec3 = cc.Vec3;
export const view = cc.view;
export const ResolutionPolicy = cc.ResolutionPolicy;
export const Layers = { Enum: { UI_2D: 1 } };
export const sys = { isNative: cc.sys.isNative, os: cc.sys.os,
  OS: { IOS: cc.sys.OS_IOS, ANDROID: cc.sys.OS_ANDROID } };
declare const jsb: { reflection: { callStaticMethod: (...args: string[]) => unknown } };
// Resolve lazily so editor/web preview can load the host without a native bridge.
export const native = { reflection: { callStaticMethod: (...args: string[]): unknown => {
  if (!cc.sys.isNative || typeof jsb === 'undefined') throw new Error('Native performance bridge unavailable');
  return jsb.reflection.callStaticMethod(...args);
} } };
export const game = {
  get frameRate(): number { return cc.game.getFrameRate(); },
  set frameRate(value: number) { cc.game.setFrameRate(value); },
  on: cc.game.on.bind(cc.game), off: cc.game.off.bind(cc.game),
};

/** Creator 2 stores UI geometry on the node, rather than a UITransform. */
@cc._decorator.ccclass('FTPerfUITransform2')
export class UITransform extends cc.Component {
  setContentSize(width: number, height: number): void { this.node.setContentSize(width, height); }
  convertToNodeSpaceAR(point: cc.Vec3): cc.Vec2 {
    return this.node.convertToNodeSpaceAR(cc.v2(point.x, point.y));
  }
}
