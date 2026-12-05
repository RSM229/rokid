const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const root = path.join(__dirname, '../miniprogram')
const page = fs.readFileSync(path.join(root, 'pages/agent/index.ts'), 'utf8')
const template = fs.readFileSync(path.join(root, 'pages/agent/index.wxml'), 'utf8')
const styles = fs.readFileSync(path.join(root, 'pages/agent/index.wxss'), 'utf8')

function load(file, requireMap = {}) {
  const source = fs.readFileSync(file, 'utf8')
  const js = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
  }).outputText
  const box = { exports: {} }
  const localRequire = id => requireMap[id] || require(id)
  new Function('exports', 'module', 'require', js)(box.exports, box, localRequire)
  return box.exports
}

test('all message setData paths go through withMarkdownBlocks', () => {
  assert.match(page, /withMarkdownBlocks\(withMentionSegments\(m\)\)/)
  assert.doesNotMatch(page, /if \(msg\.role === 'assistant' && msg\.text\) \{\s*msg = \{ \.\.\.msg, text: cleanMarkdown/)
})

test('template renders tables, lists, headings and expandable rows', () => {
  assert.match(template, /item\.blocks && item\.blocks\.length/)
  assert.match(template, /block\.type === 'table'/)
  assert.match(template, /md-table-scroll/)
  assert.match(template, /block\.visibleRows/)
  assert.match(template, /bindtap="toggleBlockRows"/)
  assert.match(template, /block\.type === 'list'/)
  assert.match(template, /block\.type === 'code'/)
})

test('styles provide mobile table and typography tokens', () => {
  assert.match(styles, /\.md-table-scroll \{ width: 100%; \}/)
  assert.match(styles, /\.md-td \{[^}]*font-size: 24rpx/)
  assert.match(styles, /\.md-heading-1 \{ font-size: 32rpx; \}/)
  assert.match(styles, /\.md-paragraph \{[^}]*line-height: 1\.65/)
})

test('withMarkdownBlocks parses tables, cleans fallback text and is idempotent', () => {
  const parser = load(path.join(root, 'utils/markdown-blocks.ts'))
  const markdown = load(path.join(root, 'utils/markdown.ts'))
  const decorator = load(path.join(root, 'utils/message-markdown.ts'), {
    './markdown-blocks': parser,
    './markdown': markdown,
  })
  const message = decorator.withMarkdownBlocks({
    role: 'assistant',
    text: '**标题**\n\n| a | b |\n|---|---|\n| 1 | 2 |',
  })
  assert.ok(Array.isArray(message.blocks))
  const table = message.blocks.find(block => block.type === 'table')
  assert.ok(table)
  assert.equal(table.header.length, 2)
  assert.equal(table.visibleRows.length, 1)
  assert.equal(table.expandable, false)
  assert.equal(message.text.includes('**'), false)
  assert.equal(decorator.withMarkdownBlocks(message), message)
})

test('toggleBlockRows expands and collapses table rows', () => {
  assert.match(page, /toggleBlockRows\(event: WechatMiniprogram\.TouchEvent\)/)
  assert.match(page, /visibleRows: expanded \? table\.rows : table\.rows\.slice\(0, 8\)/)
})
