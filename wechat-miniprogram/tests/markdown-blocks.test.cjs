const test = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const ts = require('typescript')

const sourcePath = path.join(__dirname, '../miniprogram/utils/markdown-blocks.ts')
const source = fs.readFileSync(sourcePath, 'utf8')
const js = ts.transpileModule(source, {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2020 },
}).outputText
const moduleBox = { exports: {} }
new Function('exports', 'module', 'require', js)(moduleBox.exports, moduleBox, require)
const { parseMarkdown } = moduleBox.exports

function blockText(block) {
  return (block.segments || []).map(item => item.text).join('')
}

test('parses a table into header and rows', () => {
  const blocks = parseMarkdown([
    '**监理日志**',
    '',
    '| 填格位置 | 内容 |',
    '|---|---|',
    '| 第4行 | 表号顺序号 |',
    '| 第5行 | 工程名称 |',
  ].join('\n'))
  const table = blocks.find(block => block.type === 'table')
  assert.ok(table)
  assert.equal(table.header.length, 2)
  assert.equal(table.rows.length, 2)
  assert.equal(table.header[0][0].text, '填格位置')
  assert.equal(table.rows[0][1][0].text, '表号顺序号')
})

test('keeps escaped pipes inside one cell and supports alignment row', () => {
  const blocks = parseMarkdown('| a | b |\n|:---|---:|\n| x\\|y | z |\n')
  const table = blocks.find(block => block.type === 'table')
  assert.ok(table)
  assert.equal(table.rows[0].length, 2)
  assert.equal(table.rows[0][0][0].text, 'x|y')
})

test('parses a 45x28 table without losing rows or columns', () => {
  const header = Array.from({ length: 28 }, (_, i) => `列${i + 1}`)
  const lines = [
    `| ${header.join(' | ')} |`,
    `| ${header.map(() => '---').join(' | ')} |`,
    ...Array.from({ length: 45 }, (_, row) =>
      `| ${Array.from({ length: 28 }, (_, col) => `R${row}C${col}`).join(' | ')} |`),
  ]
  const blocks = parseMarkdown(lines.join('\n'))
  const table = blocks.find(block => block.type === 'table')
  assert.ok(table)
  assert.equal(table.header.length, 28)
  assert.equal(table.rows.length, 45)
  assert.equal(table.rows[44][27][0].text, 'R44C27')
})

test('parses headings, ordered and nested lists, code, quote, hr', () => {
  const blocks = parseMarkdown([
    '## 标题',
    '',
    '1. 第一项',
    '  - 子项',
    '',
    '```json',
    '{"a":1}',
    '```',
    '',
    '> 引用',
    '',
    '---',
  ].join('\n'))
  assert.equal(blocks[0].type, 'heading')
  const list = blocks.find(block => block.type === 'list')
  assert.equal(list.ordered, true)
  assert.equal(list.items[1].depth, 1)
  const code = blocks.find(block => block.type === 'code')
  assert.equal(code.lang, 'json')
  assert.match(code.text, /"a":1/)
  assert.ok(blocks.some(block => block.type === 'quote'))
  assert.ok(blocks.some(block => block.type === 'hr'))
})

test('does not parse a table inside a code fence', () => {
  const blocks = parseMarkdown('```\n| a | b |\n|---|---|\n```')
  assert.equal(blocks.filter(block => block.type === 'table').length, 0)
  assert.equal(blocks[0].type, 'code')
})

test('keeps inline bold, code and citation segments', () => {
  const blocks = parseMarkdown('这是 **重点** 和 `code`，来源 [[2]]。')
  const paragraph = blocks[0]
  assert.equal(paragraph.type, 'paragraph')
  assert.ok(paragraph.segments.some(item => item.bold && item.text === '重点'))
  assert.ok(paragraph.segments.some(item => item.code && item.text === 'code'))
  assert.ok(paragraph.segments.some(item => item.cite && item.text === '[[2]]'))
})

test('falls back to a paragraph instead of dropping unknown text', () => {
  const blocks = parseMarkdown('普通段落\n第二行')
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].type, 'paragraph')
  assert.match(blockText(blocks[0]), /普通段落/)
  assert.match(blockText(blocks[0]), /第二行/)
})

test('parses 10k characters under 50ms', () => {
  const text = Array.from({ length: 200 }, (_, i) =>
    `## 段${i}\n- 条目 ${i}\n| a | b |\n|---|---|\n| ${i} | x |`).join('\n')
  const started = Date.now()
  const blocks = parseMarkdown(text)
  const elapsed = Date.now() - started
  assert.ok(blocks.length > 0)
  assert.ok(elapsed < 50, `parse took ${elapsed}ms`)
})

test('renders 20 representative table fixtures without losing columns', () => {
  for (let index = 0; index < 20; index += 1) {
    const columns = 2 + (index % 5)
    const rows = 1 + (index % 4)
    const header = Array.from({ length: columns }, (_, col) => `H${index}-${col}`)
    const body = Array.from({ length: rows }, (_, row) =>
      `| ${Array.from({ length: columns }, (_, col) => `R${row}C${col}`).join(' | ')} |`)
    const blocks = parseMarkdown([
      `| ${header.join(' | ')} |`,
      `| ${header.map(() => '---').join(' | ')} |`,
      ...body,
    ].join('\n'))
    const table = blocks.find(block => block.type === 'table')
    assert.ok(table, `fixture ${index} not parsed as table`)
    assert.equal(table.header.length, columns, `fixture ${index} header`)
    assert.equal(table.rows.length, rows, `fixture ${index} rows`)
  }
})
