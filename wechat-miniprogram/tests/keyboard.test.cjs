const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

function loadKeyboard() {
  const source = fs.readFileSync(
    path.join(__dirname, '../miniprogram/pages/agent/keyboard.ts'),
    'utf8',
  )
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019 },
  }).outputText
  const mod = { exports: {} }
  new Function('exports', 'require', 'module', '__filename', '__dirname', output)(
    mod.exports, require, mod, 'keyboard.js', __dirname,
  )
  return mod.exports
}

test('viewport unchanged keeps raw keyboard height', () => {
  const { computeKeyboardInset } = loadKeyboard()
  assert.equal(computeKeyboardInset(300, 800, 800), 300)
})

test('viewport already shrunk by keyboard needs no extra inset', () => {
  const { computeKeyboardInset } = loadKeyboard()
  assert.equal(computeKeyboardInset(300, 800, 500), 0)
})

test('partial viewport shrink subtracts only the remainder', () => {
  const { computeKeyboardInset } = loadKeyboard()
  assert.equal(computeKeyboardInset(300, 800, 650), 150)
})

test('closed keyboard has zero inset', () => {
  const { computeKeyboardInset } = loadKeyboard()
  assert.equal(computeKeyboardInset(0, 800, 800), 0)
})
