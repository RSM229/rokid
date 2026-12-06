# W3 work_record 竖切第一刀：S1 归一化下沉（2026-12-07）

## 1. 范围

只搬 `_create_work_record` 的 S1：

- 内容归一化；
- 水印尾部分离；
- 占位词判定；
- 部位/工序归一化；
- `station_process` 与 `content` 的兜底。

不搬：

- 记录类型推断；
- 表单合同；
- 类型专属逻辑；
- DB 写入；
- 两处 commit（平行检验、工作记录）。

## 2. 改动

新模块 `app/services/work_record_normalize.py`：

- `_PLACEHOLDER_WORDS`
- `content_is_placeholder`
- `normalize_content(args) -> (content, raw, watermark_tail)`
- `normalize_section_location(args, content) -> (section, location, content)`

`agent_tools._create_work_record` 改为：

```python
content, _content_raw, _wm_tail = normalize_content(args)
section, location, content = normalize_section_location(args, content)
```

- 保留 args 原地变异语义；
- `_content_is_placeholder` 由 agent_tools re-export，旧调用不变；
- 不改变后续类型/表单/DB 逻辑。

## 3. 规模

```
agent_tools.py 4435 → 4370 行（-65）
work_record_normalize.py 新增约 80 行
```

`_create_work_record` 仍约 758 行；本刀只做等价归一化，不声称已拆完。

## 4. 依赖门禁

```
cycles=0
service_to_router=0
agent_endpoints=42
agent_tools funcs=108
```

依赖方向：

```
agent_tools -> work_record_normalize -> agent_tools_read
```

`work_record_normalize` 不反向 import agent_tools。

## 5. 验证

```
test_agent_write_through.py
test_agent_acceptance_contract.py
42 passed, 4 failed
```

失败 4 个：

- `test_video_phrases_are_write_through`（既有基线）
- `test_write_through_creates_record_even_with_missing_required_fields`（既有基线）
- `test_final_confirmation_reply_is_plain_text_no_form`
- `test_missing_photo_status_hint_kept_in_reply`

后两个是**源码字符串断言**，断言 `app/routers/agent.py` 里仍保留旧布局；
`git stash` 掉本刀后**同样失败**，属于路由拆分后的测试基线，不是 S1 行为回归。

生产：

```
HEALTH=200
```

## 6. 风险

- S1 的 `args` 原地变异被保留，但 helper 返回三元组，调用顺序必须保持一致；
- 占位词表从 agent_tools 搬走，需通过 re-export 兼容旧调用；
- 没有改 commit/事务，W3 交易问题仍未解决；
- 测试中的源码字符串断言已过时，后续单独修测试，不在本刀夹带。

## 7. 下一刀

W3 第二刀：S9–S10（构造 ORM + 写库/commit）。

- 先抽 `build_work_record`（纯构造）并做等价测试；
- 再把 add/flush/audit/commit 收进 repository/application UoW；
- 最后处理平行检验分支的 2104 commit；
- 不在同一刀改类型专属逻辑。
