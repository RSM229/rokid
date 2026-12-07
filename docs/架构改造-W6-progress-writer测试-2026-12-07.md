# W6：progress-writer 行为测试（2026-12-07）

## 1. 目标

前一轮把进度批量写入抽成 `progress-writer.ts`，但只有 tsc/源码断言，
没有真实行为测试。本轮补 Node 单测。

## 2. 方法

Node 不能直接 require TS，因此测试用 TypeScript `transpileModule` 把
`progress-writer.ts` 转成 CommonJS 后执行：

```js
const output = ts.transpileModule(source, {
  compilerOptions: { module: CommonJS, target: ES2019 },
}).outputText
new Function('exports', 'require', 'module', ...)(...)
```

`progress-writer.ts` 不依赖 wx/DOM，适合这种测试。

## 3. 覆盖

`tests/progress-writer.test.cjs`：

1. 非 terminal 事件 60ms 批处理：
   - 两个 report 只产生一个 batch；
   - batch 内 2 个事件；
   - onPersisted 每个事件各一次。
2. terminal 事件立即 flush：
   - report 后 sendBatch 立即调用一次。
3. sendBatch 抛错：
   - report promise 不 reject；
   - onPersisted 不被调用。

## 4. 结果

```
npm test
# tests 227
# pass 227
# fail 0
```

原 224 tests -> 227。

## 5. 边界

- 测试的是抽出的 controller，不是页面/poller；
- 不覆盖真实网络/小程序定时器；
- 仍没有真机 e2e；
- TypeScript 转译依赖 devDependency `typescript`。
