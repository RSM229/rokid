# 架构改造 Slice 11：project_member_rules 下沉，破 auth/project 环（2026-12-06）

## 1. 目标

破：

```
routers.auth -> routers.project
routers.project -> routers.auth
```

auth 只反向依赖 project 的两个岗位规则函数。

## 2. 改动

新建 `app/services/project_member_rules.py`：

- `validate_member_roles`
- `assert_exclusive_ok`

从 `routers/project.py` 搬到 service：

- `routers/project.py` 保留 import alias：

```python
from app.services.project_member_rules import (
    assert_exclusive_ok as _assert_exclusive_ok,
    validate_member_roles as _validate_member_roles,
)
```

- `routers/auth.py` 三处延迟 import 改为 service；
- 不再 `from app.routers.project import ...`。

## 3. 规模

```
project.py 1807 → 1760 行
project_member_rules.py 新增 ~60 行
```

## 4. 验证

```
tests/test_auth_tokens.py
tests/test_create_user_optional_role_project.py
tests/test_project_new_fields.py
tests/test_project_org_isolation.py
tests/test_project_join_requests.py

24 passed
health 200
```

## 5. 依赖门禁

```
service_to_router=0
cycles=3   # 4 → 3
```

auth/project 环消失。

剩余环：

```
54：app.db + models（基础层）
2：form_renderer/municipal_fillers
2：daily_diary_service/period_report_service
```

## 6. 风险

- project 仍 import auth 的鉴权 helper（单向，不再是环）；
- 两个规则函数的 DB 查询/HTTPException 行为逐行搬运；
- 24 测试覆盖账号/项目/加入申请。

## 7. 下一步

1. daily/period 2 环；
2. form_renderer/municipal_fillers 2 环；
3. 再进入 tools 文件拆分。
