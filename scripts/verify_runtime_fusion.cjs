#!/usr/bin/env node
/**
 * 阶段一核验：融合设计文档的源码引用必须能落到真实 file:line。
 * 运行：node scripts/verify_runtime_fusion.cjs
 */
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

const ROOT = path.resolve(__dirname, '..');
const CODEX = process.env.CODEX_DIR || 'C:/Users/NJHTR/IdeaProjects/codex';
const DSH = process.env.DSH_DIR || path.join(ROOT, 'tmp/dsh-git');
const DOC = path.join(ROOT, 'docs/agent-runtime-fusion-design.md');

if (!fs.existsSync(DOC)) {
  console.error('FAIL: design doc missing:', DOC);
  process.exit(1);
}
const text = fs.readFileSync(DOC, 'utf8');

const required = [
  '逐函数差距表',
  '采纳的设计决策',
  'INCONCLUSIVE',
  '阶段二实现顺序',
  '核验脚本契约',
];
for (const section of required) {
  if (!text.includes(section)) {
    console.error('FAIL: missing section:', section);
    process.exit(1);
  }
}
for (const bad of ['差不多', '基本一致']) {
  if (text.includes(bad)) {
    console.error('FAIL: vague wording found:', bad);
    process.exit(1);
  }
}

function walk(dir, out = []) {
  if (!fs.existsSync(dir)) return out;
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === 'node_modules' || entry.name === '.git') continue;
      walk(full, out);
    } else {
      out.push(full);
    }
  }
  return out;
}

const codexFiles = walk(CODEX);
const dshFiles = walk(DSH);
const backendFiles = walk(path.join(ROOT, 'cloud-backend/app'));

function resolveCitation(rawPath) {
  const normalized = rawPath.replace(/\\/g, '/');
  if (normalized.startsWith('codex-rs/')) {
    return path.join(CODEX, normalized);
  }
  if (normalized.startsWith('packages/')) {
    return path.join(DSH, normalized);
  }
  if (normalized.startsWith('app/')) {
    return path.join(ROOT, 'cloud-backend', normalized);
  }
  if (normalized === 'README.zh.md') {
    return path.join(DSH, 'packages/attachment/attachment/README.zh.md');
  }
  if (normalized.startsWith('attachment/README.zh.md')) {
    return path.join(DSH, 'packages/attachment/attachment/README.zh.md');
  }
  if (normalized.startsWith('session/types.ts')) {
    return path.join(DSH, 'packages/core/session/src/types.ts');
  }
  if (normalized.startsWith('contracts.ts')) {
    return path.join(DSH, 'packages/core/tools/src/contracts.ts');
  }
  if (normalized.startsWith('pipeline.ts')) {
    return path.join(DSH, 'packages/core/tools/src/pipeline.ts');
  }
  if (normalized.startsWith('agent.ts')) {
    return path.join(DSH, 'packages/core/agent-loop/src/agent.ts');
  }
  if (normalized.startsWith('turn.rs')) {
    return path.join(CODEX, 'codex-rs/core/src/session/turn.rs');
  }
  if (normalized.startsWith('history.rs')) {
    return path.join(CODEX, 'codex-rs/core/src/context_manager/history.rs');
  }

  const suffix = '/' + normalized.replace(/^\.\//, '');
  const candidates = [...codexFiles, ...dshFiles, ...backendFiles].filter(
    (file) => file.replace(/\\/g, '/').endsWith(suffix),
  );
  if (candidates.length === 1) return candidates[0];
  return null;
}

const citations = [...text.matchAll(/([A-Za-z0-9_./-]+\.(?:rs|ts|py|cjs|md)):(\d+)/g)];
if (citations.length < 20) {
  console.error('FAIL: too few citations:', citations.length);
  process.exit(1);
}

const failures = [];
const checked = new Set();
for (const match of citations) {
  const rawPath = match[1];
  const line = Number(match[2]);
  const key = rawPath + ':' + line;
  if (checked.has(key)) continue;
  checked.add(key);
  const file = resolveCitation(rawPath);
  if (!file || !fs.existsSync(file)) {
    failures.push(`${key} -> unresolved file`);
    continue;
  }
  // 后端引用按 HEAD 基线读，避免工作区未提交改动导致行号漂移；
  // Codex/DSH 是独立 checkout，直接读工作区文件。
  let lines;
  const normalized = rawPath.replace(/\\/g, '/');
  if (normalized.startsWith('app/')) {
    try {
      const out = execFileSync('git', ['-C', ROOT, 'show', `HEAD:cloud-backend/${normalized}`], {
        encoding: 'utf8',
        maxBuffer: 8 * 1024 * 1024,
      });
      lines = out.split(/\r?\n/);
    } catch {
      lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
    }
  } else {
    lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  }
  if (!Number.isInteger(line) || line < 1 || line > lines.length) {
    failures.push(`${key} -> line out of range (${lines.length})`);
    continue;
  }
  const content = lines[line - 1].trim();
  if (!content) {
    failures.push(`${key} -> blank line`);
  }
}

const tableRows = text.split(/\r?\n/).filter((line) => line.startsWith('| L') || line.startsWith('| T') || line.startsWith('| E') || line.startsWith('| X') || line.startsWith('| S') || line.startsWith('| A') || line.startsWith('| F'));
if (tableRows.length < 20) {
  console.error('FAIL: gap table too small:', tableRows.length);
  process.exit(1);
}

if (failures.length) {
  console.error('FAIL:', failures.length, 'citation problem(s)');
  for (const failure of failures.slice(0, 20)) console.error(' -', failure);
  process.exit(1);
}

console.log(`PASS: ${checked.size} citations resolved, ${tableRows.length} gap rows, source lines non-empty.`);
