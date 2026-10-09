/** ES2019 helpers absent in some Creator 2 JSB engines. No clock substitution. */
const root = Function('return this')() as typeof globalThis;
if (typeof root.globalThis === 'undefined') Object.defineProperty(root, 'globalThis', {value: root, configurable: true});
if (typeof Object.fromEntries !== 'function') {
  Object.fromEntries = function(entries: Iterable<readonly [PropertyKey, unknown]>) {
    const result: Record<PropertyKey, unknown> = {};
    for (const [key, value] of entries) {
      Object.defineProperty(result, key, {value, writable: true, enumerable: true, configurable: true});
    }
    return result;
  } as typeof Object.fromEntries;
}
