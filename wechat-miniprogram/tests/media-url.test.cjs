const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

function loadMediaUrl() {
  const source = fs.readFileSync(
    path.join(__dirname, '../miniprogram/pages/agent/media-url.ts'),
    'utf8',
  )
  const output = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2019 },
  }).outputText
  const mod = { exports: {} }
  new Function('exports', 'require', 'module', '__filename', '__dirname', output)(
    mod.exports, require, mod, 'media-url.js', __dirname,
  )
  return mod.exports
}

test('attachment media keeps /api prefix and token', () => {
  const { buildMediaUrl } = loadMediaUrl()
  assert.equal(
    buildMediaUrl('/media/attachment/189/image', 'https://host/api', 'tok'),
    'https://host/api/media/attachment/189/image?access_token=tok',
  )
})

test('uploads/exports use site root and token', () => {
  const { buildMediaUrl } = loadMediaUrl()
  assert.equal(
    buildMediaUrl('/uploads/a.jpg', 'https://host/api', 'tok'),
    'https://host/uploads/a.jpg?access_token=tok',
  )
  assert.equal(
    buildMediaUrl('/exports/a.pdf', 'https://host/api', 'tok'),
    'https://host/exports/a.pdf?access_token=tok',
  )
})

test('no token means no access_token query', () => {
  const { buildMediaUrl } = loadMediaUrl()
  assert.equal(
    buildMediaUrl('/media/attachment/189/image', 'https://host/api'),
    'https://host/api/media/attachment/189/image',
  )
})

test('refresh full media URL adds /api and refreshes token', () => {
  const { refreshMediaTokenValue } = loadMediaUrl()
  assert.equal(
    refreshMediaTokenValue(
      'https://host/media/attachment/189/image?access_token=old',
      'tok',
    ),
    'https://host/api/media/attachment/189/image?access_token=tok',
  )
  assert.equal(
    refreshMediaTokenValue(
      'https://host/api/media/attachment/189/image?access_token=old',
      'tok',
    ),
    'https://host/api/media/attachment/189/image?access_token=tok',
  )
  assert.equal(
    refreshMediaTokenValue('https://host/uploads/a.jpg?access_token=old', 'tok'),
    'https://host/uploads/a.jpg?access_token=tok',
  )
})

test('refresh without token strips old token', () => {
  const { refreshMediaTokenValue } = loadMediaUrl()
  assert.equal(
    refreshMediaTokenValue('https://host/api/media/attachment/189/image?access_token=old'),
    'https://host/api/media/attachment/189/image',
  )
})
