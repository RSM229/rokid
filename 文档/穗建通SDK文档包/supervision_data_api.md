# 监理系统数据采集接口对接开发手册

## 通用说明

### 请求方式

所有接口统一使用 **POST** 请求。

### 接口地址

接口路径统一格式为：

```
POST http://{ip:port}/tenantgz/e-api/ods/push/{接口标识}
```

例如：

```
POST http://{ip:port}/tenantgz/e-api/ods/push/patrol_record
```

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |
| Content-Type | 是 | 固定为：application/json |

### 请求体格式

所有接口请求体统一包装在 `data` 字段中：

```json
{
  "data": {
    "id": 1,
    "projectCode": "PRJ202600000854",
    "...": "..."
  }
}
```

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码，0 表示成功 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型 |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT / UPDATE / DUPLICATE_INSERT / DUPLICATE_UPDATE |

## 接口清单

| 接口编码 | 接口名称 | 实体类型 | API Path |
|----------|----------|----------|----------|
| DATA-IN-SUP-001 | 巡视记录采集 | `SUPERVISOR_PATROL` | `/push/patrol_record` |
| DATA-IN-SUP-002 | 旁站记录采集 | `SUPERVISOR_STATION` | `/push/station_record` |
| DATA-IN-SUP-003 | 平行检验记录采集 | `SUPERVISOR_PARALLEL_INSPECT` | `/push/parallel_inspect` |
| DATA-IN-SUP-004 | 安全预警采集 | `SUPERVISOR_HAZARD` | `/push/safety_warning` |
| DATA-IN-SUP-005 | 验收记录采集 | `SUPERVISOR_ACCEPTANCE` | `/push/acceptance_record` |
| DATA-IN-SUP-006 | 监理日志采集 | `SUPERVISOR_DAILY_LOG` | `/push/daily_log` |
| DATA-IN-SUP-007 | 监理月报采集 | `SUPERVISOR_MONTHLY_REPORT` | `/push/monthly_report` |
| DATA-IN-SUP-008 | 整改通知单采集 | `SUPERVISOR_RECTIFY_NOTICE` | `/push/rectify_notice` |
| DATA-IN-SUP-009 | 整改复查意见采集 | `SUPERVISOR_RECTIFY_REVIEW` | `/push/rectify_review` |
| DATA-IN-SUP-010 | 会议记录采集 | `SUPERVISOR_MEETING` | `/push/meeting_record` |
| DATA-IN-SUP-011 | 人员履职采集 | `SUPERVISOR_PERSONNEL_DUTY` | `/push/personnel_duty` |
| DATA-IN-SUP-012 | 材料进场验收采集 | `SUPERVISOR_MATERIAL_CHECK` | `/push/material_check` |
| DATA-IN-SUP-013 | 设备进场验收采集 | `SUPERVISOR_EQUIPMENT_CHECK` | `/push/equipment_check` |
| DATA-IN-SUP-014 | 工程指令采集 | `SUPERVISOR_INSTRUCTION` | `/push/project_instruction` |
| DATA-IN-SUP-015 | 班前活动记录采集 | `SUPERVISOR_PRE_SHIFT` | `/push/pre_shift_record` |
| DATA-IN-SUP-016 | 监理机构人员信息采集 | `SUPERVISOR_PERSONNEL` | `/push/personnel_info` |
| DATA-IN-SUP-017 | 监理规划/实施细则采集 | `SUPERVISOR_PLAN` | `/push/supervisor_plan` |
| DATA-IN-SUP-018 | 工程变更采集 | `SUPERVISOR_CHANGE` | `/push/project_change` |
| DATA-IN-SUP-019 | 监理报告/总结/评估采集 | `SUPERVISOR_REPORT` | `/push/supervisor_report` |
| DATA-IN-SUP-020 | 监理联系单/其他用表采集 | `SUPERVISOR_CONTACT` | `/push/contact_record` |
| DATA-IN-SUP-021 | 见证取样采集 | `SUPERVISOR_WITNESS_SAMPLING` | `/push/witness_sampling` |

---

## 1. DATA-IN-SUP-001 巡视记录采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/patrol_record` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-001 |
| 实体类型 | `SUPERVISOR_PATROL` |
| 接口描述 | 监理人员日常巡视检查记录，包括安全巡视、质量巡视等 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| patrolNo | String | 否 | 巡视记录编号；无独立列，扩展写入 `record_content` |
| projectCode | String | 是 | 项目编码 |
| userId | String | 否 | 记录人 ID；映射为巡检人员编码 |
| userName | String | 是 | 记录人姓名；无独立列，扩展写入 `record_content` |
| patrolDate | String | 是 | 巡视日期，格式 `yyyy-MM-dd` |
| patrolStartTime | String | 是 | 巡视开始时间，格式 `HH:mm:ss` |
| patrolEndTime | String | 否 | 巡视结束时间，格式 `HH:mm:ss` |
| patrolArea | String | 是 | 巡视区域 / 部位 |
| contentType | String | 是 | 巡视内容分类 / 巡视类型（安全/质量）；映射为巡检项 |
| sceneDesc | String | 是 | 现场情况描述 |
| constructionUnit | String | 否 | 施工单位；无独立列，扩展写入 `record_content` |
| constructionProgressDesc | String | 否 | 施工进度描述；扩展写入 `record_content` |
| constructionAsDesign | Integer | 否 | 是否按设计/标准/方案施工：`1-是` `0-否`；扩展写入 `record_content` |
| materialQualified | Integer | 否 | 材料构配件设备是否合格：`1-是` `0-否`；扩展写入 `record_content` |
| qualityStaffOnJob | Integer | 否 | 质量管理人员是否到位：`1-是` `0-否`；扩展写入 `record_content` |
| specialWorkCertified | Integer | 否 | 特种作业人员是否持证上岗：`1-是` `0-否`；扩展写入 `record_content` |
| weather | String | 否 | 天气情况，枚举见 6.2；无独立列，扩展写入 `record_content` |
| temperatureHigh | BigDecimal | 否 | 最高气温；无独立列，扩展写入 `record_content` |
| temperatureLow | BigDecimal | 否 | 最低气温；无独立列，扩展写入 `record_content` |
| longitude | BigDecimal | 否 | 经度 |
| latitude | BigDecimal | 否 | 纬度 |
| constructionPersonnel | String | 否 | 施工单位人员；扩展写入 `record_content` |
| supervisionPersonnel | String | 否 | 监理人员；扩展写入 `record_content` |
| patrolStatus | String | 否 | 巡视情况；扩展写入 `record_content` |
| foundProblems | String | 否 | 发现问题；扩展写入 `record_content` |
| handlingStatus | String | 否 | 处理情况；扩展写入 `record_content` |
| photoUrls | Array[String] | 是 | 照片 URL 列表 |
| signatureUrl | String | 否 | 签名 URL；无独立列，扩展写入 `record_content` |
| status | Integer | 是 | 状态：`1-草稿` `2-已提交` `3-已锁定` |
| problems | Array[Problem] | 否 | 问题列表，见第 6 节；结构化后扩展写入 `record_content` |
| createdTime | String | 是 | 创建时间，格式 `yyyy-MM-dd HH:mm:ss` |
| updatedTime | String | 是 | 更新时间，格式 `yyyy-MM-dd HH:mm:ss` |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_PATROL` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/patrol_record' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"patrolNo":"示例patrolNo","projectCode":"PRJ202600000854","userId":"12345","userName":"张三","patrolDate":"2026-04-25","patrolStartTime":"2026-04-26 08:30:00","patrolEndTime":"2026-04-26 08:30:00","patrolArea":"示例patrolArea","contentType":"示例contentType","sceneDesc":"示例sceneDesc","constructionUnit":"示例constructionUnit","constructionProgressDesc":"示例constructionProgressDesc","constructionAsDesign":1,"materialQualified":1,"qualityStaffOnJob":1,"specialWorkCertified":1,"weather":"示例weather","temperatureHigh":12.34,"temperatureLow":12.34,"longitude":113.3245,"latitude":23.1291,"constructionPersonnel":"示例constructionPersonnel","supervisionPersonnel":"示例supervisionPersonnel","patrolStatus":"进行中","foundProblems":"示例foundProblems","handlingStatus":"进行中","photoUrls":["http://xxx/1.jpg"],"signatureUrl":"http://xxx/1.jpg","status":"进行中","problems":[],"createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "patrolNo": "示例patrolNo",
        "projectCode": "PRJ202600000854",
        "userId": "12345",
        "userName": "张三",
        "patrolDate": "2026-04-25",
        "patrolStartTime": "2026-04-26 08:30:00",
        "patrolEndTime": "2026-04-26 08:30:00",
        "patrolArea": "示例patrolArea",
        "contentType": "示例contentType",
        "sceneDesc": "示例sceneDesc",
        "constructionUnit": "示例constructionUnit",
        "constructionProgressDesc": "示例constructionProgressDesc",
        "constructionAsDesign": 1,
        "materialQualified": 1,
        "qualityStaffOnJob": 1,
        "specialWorkCertified": 1,
        "weather": "示例weather",
        "temperatureHigh": 12.34,
        "temperatureLow": 12.34,
        "longitude": 113.3245,
        "latitude": 23.1291,
        "constructionPersonnel": "示例constructionPersonnel",
        "supervisionPersonnel": "示例supervisionPersonnel",
        "patrolStatus": "进行中",
        "foundProblems": "示例foundProblems",
        "handlingStatus": "进行中",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "signatureUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "problems": [],
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_PATROL",
    "srcId": "1",
    "code": "PT202607000001",
    "status": "INSERT"
  }
}
```


---

## 2. DATA-IN-SUP-002 旁站记录采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/station_record` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-002 |
| 实体类型 | `SUPERVISOR_STATION` |
| 接口描述 | 危大工程关键工序旁站监理记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| stationNo | String | 否 | 旁站记录编号 |
| projectCode | String | 是 | 项目编码 |
| userId | String | 否 | 记录人 / 旁站人 ID；映射为旁站人员编码 |
| userName | String | 是 | 记录人姓名 |
| keyPart | String | 是 | 关键部位 / 工序 |
| supervisionLocation | String | 否 | 旁站监理部位；映射为旁站部位类型 |
| divisionId | String | 否 | 分部分项 ID |
| majorHazardId | String | 否 | 危大工程 ID |
| constructionUnit | String | 否 | 施工单位 |
| constructionManager | String | 否 | 施工负责人 |
| constructionManagerSignUrl | String | 否 | 施工负责人签名 URL；映射为签名 URL |
| startTime | String | 是 | 旁站开始时间，格式 `yyyy-MM-dd HH:mm:ss` |
| endTime | String | 否 | 旁站结束时间，格式 `yyyy-MM-dd HH:mm:ss` |
| duration | Integer | 否 | 旁站时长（分钟），可服务端计算 |
| constructionDesc | String | 是 | 施工情况描述 |
| constructionStatus | String | 否 | 施工情况（结构化） |
| supervisionStatus | String | 否 | 监理情况 |
| qualityCheck | String | 否 | 质量检查情况 |
| safetyCheck | String | 否 | 安全检查情况 |
| siteConditions | String | 否 | 现场情况；合并写入 `construction_content` |
| issuesFound | String | 否 | 发现问题 |
| handlingMeasures | String | 否 | 处理措施 |
| remark | String | 否 | 备注 |
| weather | String | 否 | 天气，枚举见 6.2 |
| temperatureHigh | BigDecimal | 否 | 最高气温 |
| temperatureLow | BigDecimal | 否 | 最低气温 |
| photoUrls | Array[String] | 是 | 照片 URL 列表 |
| videoUrl | String | 否 | 现场视频 URL |
| signatureUrl | String | 否 | 签名 URL |
| status | Integer | 是 | 状态：`1-草稿` `2-已提交` `3-已锁定` |
| problems | Array[Problem] | 否 | 问题列表，见第 6 节 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_STATION` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/station_record' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"stationNo":"示例stationNo","projectCode":"PRJ202600000854","userId":"12345","userName":"张三","keyPart":"示例keyPart","supervisionLocation":"示例supervisionLocation","divisionId":"示例divisionId","majorHazardId":"示例majorHazardId","constructionUnit":"示例constructionUnit","constructionManager":"示例constructionManager","constructionManagerSignUrl":"http://xxx/1.jpg","startTime":"2026-04-26 08:30:00","endTime":"2026-04-26 08:30:00","duration":1,"constructionDesc":"示例constructionDesc","constructionStatus":"进行中","supervisionStatus":"进行中","qualityCheck":"示例qualityCheck","safetyCheck":"示例safetyCheck","siteConditions":"示例siteConditions","issuesFound":"示例issuesFound","handlingMeasures":"示例handlingMeasures","remark":"示例remark","weather":"示例weather","temperatureHigh":12.34,"temperatureLow":12.34,"photoUrls":["http://xxx/1.jpg"],"videoUrl":"http://xxx/1.jpg","signatureUrl":"http://xxx/1.jpg","status":"进行中","problems":[],"createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "stationNo": "示例stationNo",
        "projectCode": "PRJ202600000854",
        "userId": "12345",
        "userName": "张三",
        "keyPart": "示例keyPart",
        "supervisionLocation": "示例supervisionLocation",
        "divisionId": "示例divisionId",
        "majorHazardId": "示例majorHazardId",
        "constructionUnit": "示例constructionUnit",
        "constructionManager": "示例constructionManager",
        "constructionManagerSignUrl": "http://xxx/1.jpg",
        "startTime": "2026-04-26 08:30:00",
        "endTime": "2026-04-26 08:30:00",
        "duration": 1,
        "constructionDesc": "示例constructionDesc",
        "constructionStatus": "进行中",
        "supervisionStatus": "进行中",
        "qualityCheck": "示例qualityCheck",
        "safetyCheck": "示例safetyCheck",
        "siteConditions": "示例siteConditions",
        "issuesFound": "示例issuesFound",
        "handlingMeasures": "示例handlingMeasures",
        "remark": "示例remark",
        "weather": "示例weather",
        "temperatureHigh": 12.34,
        "temperatureLow": 12.34,
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "videoUrl": "http://xxx/1.jpg",
        "signatureUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "problems": [],
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_STATION",
    "srcId": "1",
    "code": "SUPST202607000001",
    "status": "INSERT"
  }
}
```


---

## 3. DATA-IN-SUP-003 平行检验记录采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/parallel_inspect` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-003 |
| 实体类型 | `SUPERVISOR_PARALLEL_INSPECT` |
| 接口描述 | 监理单位独立开展的质量平行检验记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| inspectNo | String | 否 | 平行检验编号 |
| projectCode | String | 是 | 项目编码 |
| projectName | String | 否 | 工程项目名称；无独立列，扩展写入 `inspect_record` |
| userId | String | 否 | 检验人 ID；映射为检验人编码 |
| userName | String | 是 | 检验人姓名 |
| inspectDate | String | 是 | 检验日期，格式 `yyyy-MM-dd` |
| inspectPart | String | 是 | 检验部位 |
| constructionUnit | String | 否 | 施工单位 |
| inspectBasis | String | 否 | 检查依据 |
| inspectMethod | String | 否 | 检验方法 |
| inspectEquipment | String | 否 | 检验设备 |
| designStandardRequirement | String | 否 | 设计要求 / 标准 |
| inspectItem | String | 否 | 检查项目 |
| inspectionData | String / JSON | 否 | 实测数据，以 JSON 字符串写入 JSONB |
| inspectResult | Integer | 否 | 检验结果：`1-合格/是` `0-不合格/否` |
| inspectRecord | String | 否 | 检查记录 |
| inspectConclusion | String | 否 | 检查结论 |
| handlingRecord | String | 否 | 处理记录（不合格后的处理结果） |
| photoUrls | Array[String] | 是 | 检验现场照片 URL 列表 |
| inspectPersonUrl | String | 否 | 检查人员签名 URL |
| signatureUrl | String | 否 | 复核人员签名 URL |
| status | Integer | 是 | 状态：`1-草稿` `2-已提交` `3-已锁定` |
| problems | Array[Problem] | 否 | 问题列表，见第 6 节 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_PARALLEL_INSPECT` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/parallel_inspect' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"inspectNo":"示例inspectNo","projectCode":"PRJ202600000854","projectName":"示例projectName","userId":"12345","userName":"张三","inspectDate":"2026-04-25","inspectPart":"示例inspectPart","constructionUnit":"示例constructionUnit","inspectBasis":"示例inspectBasis","inspectMethod":"示例inspectMethod","inspectEquipment":"示例inspectEquipment","designStandardRequirement":"示例designStandardRequirement","inspectItem":"示例inspectItem","inspectionData":"示例inspectionData","inspectResult":1,"inspectRecord":"示例inspectRecord","inspectConclusion":"示例inspectConclusion","handlingRecord":"示例handlingRecord","photoUrls":["http://xxx/1.jpg"],"inspectPersonUrl":"http://xxx/1.jpg","signatureUrl":"http://xxx/1.jpg","status":"进行中","problems":[],"createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "inspectNo": "示例inspectNo",
        "projectCode": "PRJ202600000854",
        "projectName": "示例projectName",
        "userId": "12345",
        "userName": "张三",
        "inspectDate": "2026-04-25",
        "inspectPart": "示例inspectPart",
        "constructionUnit": "示例constructionUnit",
        "inspectBasis": "示例inspectBasis",
        "inspectMethod": "示例inspectMethod",
        "inspectEquipment": "示例inspectEquipment",
        "designStandardRequirement": "示例designStandardRequirement",
        "inspectItem": "示例inspectItem",
        "inspectionData": "示例inspectionData",
        "inspectResult": 1,
        "inspectRecord": "示例inspectRecord",
        "inspectConclusion": "示例inspectConclusion",
        "handlingRecord": "示例handlingRecord",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "inspectPersonUrl": "http://xxx/1.jpg",
        "signatureUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "problems": [],
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_PARALLEL_INSPECT",
    "srcId": "1",
    "code": "SUPPI202607000001",
    "status": "INSERT"
  }
}
```


---

## 4. DATA-IN-SUP-004 安全预警采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/safety_warning` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-004 |
| 实体类型 | `SUPERVISOR_HAZARD` |
| 接口描述 | 安全预警数据，可作为独立隐患记录，也可被巡视 / 旁站问题引用 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| projectCode | String | 是 | 项目编码 |
| warningNo | String | 否 | 安全预警编号；映射为隐患编号 |
| discoverTime | String | 是 | 发现时间，格式 `yyyy-MM-dd HH:mm:ss`；无时间列，扩展写入 `hazard_desc` |
| discoverArea | String | 是 | 发现区域 / 楼栋 / 分区；映射为隐患位置 |
| noticeId | Long | 否 | 关联通知单 ID；扩展写入 `hazard_desc` |
| noticeNo | String | 否 | 关联通知单编号；扩展写入 `hazard_desc` |
| problemNo | String | 否 | 问题编号，格式 `ISS-yyyyMMdd-XXX`；扩展写入 `hazard_desc` |
| problemDesc | String | 是 | 问题描述；映射为隐患描述 |
| riskLevel | Integer | 否 | 风险等级：`1-一般` `2-较大` `3-重大`；映射为隐患等级 |
| discoverPosition | String | 否 | 问题所在位置；与发现区域合并写入 `hazard_location` |
| lawArticle | String | 否 | 违规条文；写入 JSONB `problem_clause` 数组 |
| lawArticleDesc | String | 否 | 违规条文详情；写入 JSONB `problem_clause` 数组 |
| problemUserName | String | 否 | 责任人姓名 |
| problemUserId | String | 否 | 责任人 ID；映射为责任人编码 |
| rectifyDeadline | String | 否 | 整改期限；映射为整改截止日期 |
| problemStatus | Integer | 否 | 问题状态：`1-待整改` `2-待复查` `3-已闭环`；映射为整改状态 |
| reformType | Integer | 否 | 整改类型；扩展写入 `rectify_requirements` |
| reformerName | String | 否 | 整改人姓名；与责任人合并写入 `responsible_user` |
| reformDate | String | 否 | 整改日期；映射为整改完成时间 |
| reformContent | String | 否 | 整改说明；扩展写入 `rectify_requirements` |
| reformImages | Array[String] | 否 | 整改照片 URL 列表；与隐患照片合并写入 `photo_urls` |
| reviewerName | String | 否 | 复查人姓名；扩展写入 `review_result` |
| reviewDate | String | 否 | 复查日期；扩展写入 `review_result` |
| rectifyResult | Integer | 否 | 整改结果；映射为复查结果 |
| photoUrls | Array[String] | 是 | 隐患照片 URL 列表 |
| signatureUrl | String | 否 | 签名图片 URL；扩展写入 `hazard_desc` |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_HAZARD` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/safety_warning' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","warningNo":"示例warningNo","discoverTime":"2026-04-26 08:30:00","discoverArea":"示例discoverArea","noticeId":1,"noticeNo":"示例noticeNo","problemNo":"示例problemNo","problemDesc":"示例problemDesc","riskLevel":1,"discoverPosition":"示例discoverPosition","lawArticle":"示例lawArticle","lawArticleDesc":"示例lawArticleDesc","problemUserName":"张三","problemUserId":"示例problemUserId","rectifyDeadline":"示例rectifyDeadline","problemStatus":"进行中","reformType":1,"reformerName":"示例reformerName","reformDate":"2026-04-25","reformContent":"示例reformContent","reformImages":[],"reviewerName":"示例reviewerName","reviewDate":"2026-04-25","rectifyResult":1,"photoUrls":["http://xxx/1.jpg"],"signatureUrl":"http://xxx/1.jpg","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "warningNo": "示例warningNo",
        "discoverTime": "2026-04-26 08:30:00",
        "discoverArea": "示例discoverArea",
        "noticeId": 1,
        "noticeNo": "示例noticeNo",
        "problemNo": "示例problemNo",
        "problemDesc": "示例problemDesc",
        "riskLevel": 1,
        "discoverPosition": "示例discoverPosition",
        "lawArticle": "示例lawArticle",
        "lawArticleDesc": "示例lawArticleDesc",
        "problemUserName": "张三",
        "problemUserId": "示例problemUserId",
        "rectifyDeadline": "示例rectifyDeadline",
        "problemStatus": "进行中",
        "reformType": 1,
        "reformerName": "示例reformerName",
        "reformDate": "2026-04-25",
        "reformContent": "示例reformContent",
        "reformImages": [],
        "reviewerName": "示例reviewerName",
        "reviewDate": "2026-04-25",
        "rectifyResult": 1,
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "signatureUrl": "http://xxx/1.jpg",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_HAZARD",
    "srcId": "1",
    "code": "HZ202607000001",
    "status": "INSERT"
  }
}
```


---

## 5. DATA-IN-SUP-005 验收记录采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/acceptance_record` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-005 |
| 实体类型 | `SUPERVISOR_ACCEPTANCE` |
| 接口描述 | 分项工程、隐蔽工程、竣工验收等验收记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| acceptanceType | String | 是 | 验收类型，枚举见 6.2 |
| divisionId | String | 否 | 分部分项 ID |
| parentDivisionId | String | 否 | 父级分部分项 ID |
| divisionLevel | Integer | 否 | 分部分项层级 |
| acceptanceNo | String | 否 | 验收编号 |
| acceptanceDate | String | 是 | 验收日期，格式 `yyyy-MM-dd` |
| organizerId | String | 否 | 组织人 ID；映射为组织人编码 |
| organizerName | String | 否 | 组织人姓名 |
| participants | String | 否 | 参与人员 |
| participantList | Array[Object] | 否 | 参会人员结构化列表（`userId`, `userName`, `unitName`, `unitType`） |
| acceptanceContent | String | 否 | 验收内容 |
| qualityStatus | String | 否 | 质量状况 |
| safetyStatus | String | 否 | 安全状况 |
| conclusion | Integer | 否 | 验收结论：`0-不合格` `1-合格` `2-整改后合格` |
| issues | String | 否 | 存在问题 |
| rectificationRequirements | String | 否 | 整改要求 |
| constructionUnitSign | String | 否 | 施工单位签字 |
| supervisionUnitSign | String | 否 | 监理单位签字 |
| designUnitSign | String | 否 | 设计单位签字 |
| constructionOwnerSign | String | 否 | 建设单位签字 |
| signSheetUrl | String | 否 | 签到表 |
| photoUrls | Array[String] | 否 | 现场照片 |
| status | Integer | 是 | 状态 |
| problems | Array[Problem] | 否 | 问题列表 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 否 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_ACCEPTANCE` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/acceptance_record' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","acceptanceType":"示例acceptanceType","divisionId":"示例divisionId","parentDivisionId":"示例parentDivisionId","divisionLevel":1,"acceptanceNo":"示例acceptanceNo","acceptanceDate":"2026-04-25","organizerId":"示例organizerId","organizerName":"示例organizerName","participants":"示例participants","participantList":[],"acceptanceContent":"示例acceptanceContent","qualityStatus":"进行中","safetyStatus":"进行中","conclusion":1,"issues":"示例issues","rectificationRequirements":"示例rectificationRequirements","constructionUnitSign":"示例constructionUnitSign","supervisionUnitSign":"示例supervisionUnitSign","designUnitSign":"示例designUnitSign","constructionOwnerSign":"示例constructionOwnerSign","signSheetUrl":"http://xxx/1.jpg","photoUrls":["http://xxx/1.jpg"],"status":"进行中","problems":[],"createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "acceptanceType": "示例acceptanceType",
        "divisionId": "示例divisionId",
        "parentDivisionId": "示例parentDivisionId",
        "divisionLevel": 1,
        "acceptanceNo": "示例acceptanceNo",
        "acceptanceDate": "2026-04-25",
        "organizerId": "示例organizerId",
        "organizerName": "示例organizerName",
        "participants": "示例participants",
        "participantList": [],
        "acceptanceContent": "示例acceptanceContent",
        "qualityStatus": "进行中",
        "safetyStatus": "进行中",
        "conclusion": 1,
        "issues": "示例issues",
        "rectificationRequirements": "示例rectificationRequirements",
        "constructionUnitSign": "示例constructionUnitSign",
        "supervisionUnitSign": "示例supervisionUnitSign",
        "designUnitSign": "示例designUnitSign",
        "constructionOwnerSign": "示例constructionOwnerSign",
        "signSheetUrl": "http://xxx/1.jpg",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "status": "进行中",
        "problems": [],
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_ACCEPTANCE",
    "srcId": "1",
    "code": "SUPAC202607000001",
    "status": "INSERT"
  }
}
```


---

## 6. DATA-IN-SUP-006 监理日志采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/daily_log` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-006 |
| 实体类型 | `SUPERVISOR_DAILY_LOG` |
| 接口描述 | 监理人员每日工作日志 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| logNo | String | 否 | 日志编号 |
| projectName | String | 是 | 工程项目名称；无独立列，扩展写入 `construction_content` |
| projectCode | String | 是 | 项目编码 |
| logDate | String | 是 | 日期，格式 `yyyy-MM-dd` |
| weekday | Integer | 否 | 星期：`1`-周一 ~ `7`-周日 |
| temperatureHigh | BigDecimal | 否 | 最高气温 |
| temperatureLow | BigDecimal | 否 | 最低气温 |
| weatherMorning | String | 否 | 上午天气，枚举见 6.2 |
| weatherAfternoon | String | 否 | 下午天气 |
| weatherNight | String | 否 | 晚上天气 |
| constructionLocation | String | 否 | 施工部位 |
| constructionContent | String | 否 | 施工内容 |
| constructionPersonnel | String | 否 | 施工单位人员 |
| supervisionPersonnel | String | 否 | 监理人员 |
| constructionProgress | String | 否 | 当日施工进展情况 |
| sideStationStatus | String | 否 | 旁站情况 |
| patrolStatus | String | 否 | 巡视情况 |
| supervisionMaterialCheck | String | 否 | 材料进场报审取样情况 |
| supervisionOnSiteWork | String | 否 | 旁站巡视平行检验情况 |
| supervisionAcceptanceTest | String | 否 | 验收抽测情况 |
| supervisionOtherWork | String | 否 | 其他监理工作 |
| foundProblems | String | 否 | 发现问题 |
| handlingStatus | String | 否 | 处理情况 |
| problemsAndTreatment | String | 否 | 问题及处理情况（保留兼容） |
| relatedMeetings | String | 否 | 会议 |
| relatedOfficialDocs | String | 否 | 重要发文 |
| relatedClosureRecords | String | 否 | 闭合记录 |
| relatedDataReport | String | 否 | 资料上报 |
| relatedOtherMatters | String | 否 | 其他事项 |
| professionalSupervisorSign | String | 否 | 专业监理签名 |
| chiefSupervisorSign | String | 否 | 总监签名 |
| chiefReview | String | 否 | 总监审查意见 |
| chiefReviewDate | String | 否 | 总监审查日期 |
| reviewDate | String | 否 | 审阅日期，格式 `yyyy-MM-dd`；映射为总监审查日期 |
| status | Integer | 是 | 状态：`1-生成中` `2-预览中` `3-已归档` |
| logImages | Array[String] | 否 | 监理日志图片 URL 列表 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_DAILY_LOG` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/daily_log' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"logNo":"示例logNo","projectName":"示例projectName","projectCode":"PRJ202600000854","logDate":"2026-04-25","weekday":1,"temperatureHigh":12.34,"temperatureLow":12.34,"weatherMorning":"示例weatherMorning","weatherAfternoon":"示例weatherAfternoon","weatherNight":"示例weatherNight","constructionLocation":"示例constructionLocation","constructionContent":"示例constructionContent","constructionPersonnel":"示例constructionPersonnel","supervisionPersonnel":"示例supervisionPersonnel","constructionProgress":"示例constructionProgress","sideStationStatus":"进行中","patrolStatus":"进行中","supervisionMaterialCheck":"示例supervisionMaterialCheck","supervisionOnSiteWork":"示例supervisionOnSiteWork","supervisionAcceptanceTest":"示例supervisionAcceptanceTest","supervisionOtherWork":"示例supervisionOtherWork","foundProblems":"示例foundProblems","handlingStatus":"进行中","problemsAndTreatment":"示例problemsAndTreatment","relatedMeetings":"示例relatedMeetings","relatedOfficialDocs":"示例relatedOfficialDocs","relatedClosureRecords":"示例relatedClosureRecords","relatedDataReport":"示例relatedDataReport","relatedOtherMatters":"示例relatedOtherMatters","professionalSupervisorSign":"示例professionalSupervisorSign","chiefSupervisorSign":"示例chiefSupervisorSign","chiefReview":"示例chiefReview","chiefReviewDate":"2026-04-25","reviewDate":"2026-04-25","status":"进行中","logImages":[],"createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "logNo": "示例logNo",
        "projectName": "示例projectName",
        "projectCode": "PRJ202600000854",
        "logDate": "2026-04-25",
        "weekday": 1,
        "temperatureHigh": 12.34,
        "temperatureLow": 12.34,
        "weatherMorning": "示例weatherMorning",
        "weatherAfternoon": "示例weatherAfternoon",
        "weatherNight": "示例weatherNight",
        "constructionLocation": "示例constructionLocation",
        "constructionContent": "示例constructionContent",
        "constructionPersonnel": "示例constructionPersonnel",
        "supervisionPersonnel": "示例supervisionPersonnel",
        "constructionProgress": "示例constructionProgress",
        "sideStationStatus": "进行中",
        "patrolStatus": "进行中",
        "supervisionMaterialCheck": "示例supervisionMaterialCheck",
        "supervisionOnSiteWork": "示例supervisionOnSiteWork",
        "supervisionAcceptanceTest": "示例supervisionAcceptanceTest",
        "supervisionOtherWork": "示例supervisionOtherWork",
        "foundProblems": "示例foundProblems",
        "handlingStatus": "进行中",
        "problemsAndTreatment": "示例problemsAndTreatment",
        "relatedMeetings": "示例relatedMeetings",
        "relatedOfficialDocs": "示例relatedOfficialDocs",
        "relatedClosureRecords": "示例relatedClosureRecords",
        "relatedDataReport": "示例relatedDataReport",
        "relatedOtherMatters": "示例relatedOtherMatters",
        "professionalSupervisorSign": "示例professionalSupervisorSign",
        "chiefSupervisorSign": "示例chiefSupervisorSign",
        "chiefReview": "示例chiefReview",
        "chiefReviewDate": "2026-04-25",
        "reviewDate": "2026-04-25",
        "status": "进行中",
        "logImages": [],
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_DAILY_LOG",
    "srcId": "1",
    "code": "SUPDL202607000001",
    "status": "INSERT"
  }
}
```


---

## 7. DATA-IN-SUP-007 监理月报采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/monthly_report` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-007 |
| 实体类型 | `SUPERVISOR_MONTHLY_REPORT` |
| 接口描述 | 监理单位每月向建设单位提交的工作报告 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| reportNo | String | 否 | 月报编号 |
| projectCode | String | 是 | 项目编码 |
| projectName | String | 否 | 工程项目名称；无独立列，扩展写入 `project_overview` |
| reportMonth | String | 是 | 月报月份，格式 `yyyy-MM` |
| projectOverview | String | 否 | 工程概况 |
| summary | String | 否 | 本月工程概况（保留兼容）；合并写入 `project_overview` |
| progressDesc | String | 否 | 工程进度情况 |
| qualityDesc | String | 否 | 工程质量情况 |
| safetyDesc | String | 否 | 工程安全情况 |
| supervisionWork | String | 否 | 本月监理工作 |
| issueAndMeasures | String | 否 | 存在问题及采取措施 |
| nextPlan | String | 否 | 下月监理工作重点 |
| projectPhotos | Array[String] | 否 | 工程照片说明 |
| attachmentUrls | Array[String] | 否 | 附件 URL 列表 |
| signUrl | String | 否 | 签章 URL |
| compiler | String | 否 | 编制人 |
| reviewer | String | 否 | 审核人 |
| compileDate | String | 否 | 编制日期 |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_MONTHLY_REPORT` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/monthly_report' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"reportNo":"示例reportNo","projectCode":"PRJ202600000854","projectName":"示例projectName","reportMonth":"示例reportMonth","projectOverview":"示例projectOverview","summary":"示例summary","progressDesc":"示例progressDesc","qualityDesc":"示例qualityDesc","safetyDesc":"示例safetyDesc","supervisionWork":"示例supervisionWork","issueAndMeasures":"示例issueAndMeasures","nextPlan":"示例nextPlan","projectPhotos":[],"attachmentUrls":[],"signUrl":"http://xxx/1.jpg","compiler":"示例compiler","reviewer":"示例reviewer","compileDate":"2026-04-25","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "reportNo": "示例reportNo",
        "projectCode": "PRJ202600000854",
        "projectName": "示例projectName",
        "reportMonth": "示例reportMonth",
        "projectOverview": "示例projectOverview",
        "summary": "示例summary",
        "progressDesc": "示例progressDesc",
        "qualityDesc": "示例qualityDesc",
        "safetyDesc": "示例safetyDesc",
        "supervisionWork": "示例supervisionWork",
        "issueAndMeasures": "示例issueAndMeasures",
        "nextPlan": "示例nextPlan",
        "projectPhotos": [],
        "attachmentUrls": [],
        "signUrl": "http://xxx/1.jpg",
        "compiler": "示例compiler",
        "reviewer": "示例reviewer",
        "compileDate": "2026-04-25",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_MONTHLY_REPORT",
    "srcId": "1",
    "code": "SUPMR202607000001",
    "status": "INSERT"
  }
}
```


---

## 8. DATA-IN-SUP-008 整改通知单采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/rectify_notice` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-008 |
| 实体类型 | `SUPERVISOR_RECTIFY_NOTICE` |
| 接口描述 | 质量 / 安全隐患整改通知单 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 通知单 ID |
| projectCode | String | 是 | 项目编码 |
| noticeNo | String | 是 | 通知单编号 |
| noticeType | String | 是 | 通知单类型，枚举见 6.2 |
| sourceType | String | 否 | 来源类型：`PATROL` / `STATION` / `PARALLEL` / `SAFETY` / `ACCEPTANCE`；扩展写入 `content` |
| sourceId | Long | 否 | 来源记录 ID；映射为隐患编码 |
| sourceProblemId | Long | 否 | 来源问题 ID；扩展写入 `content` |
| sourceFormNo | String | 否 | 来源表单编号；扩展写入 `content` |
| problemDesc | String | 是 | 问题描述；写入通知内容 |
| riskLevel | Integer | 否 | 风险等级；扩展写入 `content` |
| discoverPosition | String | 否 | 问题位置；扩展写入 `content` |
| lawArticle | String | 否 | 违规条文；扩展写入 `content` |
| rectifyDeadline | String | 否 | 整改期限；扩展写入 `content` |
| requiredCompletionTime | String | 否 | 要求完成时间；扩展写入 `content` |
| receiverUnit | String | 否 | 接收单位 |
| receiverName | String | 否 | 接收人；无独立列，扩展写入 `content` |
| issuerId | String | 否 | 签发人 ID；映射为发送人用户编码 |
| issuerName | String | 是 | 签发人姓名；扩展写入 `content` |
| issueDate | String | 是 | 签发日期 |
| content | String | 否 | 通知单内容 |
| replyNo | String | 否 | 回复单编号；扩展写入 `content` |
| photoUrls | Array[String] | 否 | 隐患照片；无 JSONB 列，以文本摘要扩展写入 `content` |
| signUrl | String | 否 | 签字图片 URL；扩展写入 `content` |
| constructionUnitSignatory | String | 否 | 签收人；扩展写入 `content` |
| receiptDate | String | 否 | 签收日期；扩展写入 `content` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_RECTIFY_NOTICE` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/rectify_notice' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","noticeNo":"示例noticeNo","noticeType":"示例noticeType","sourceType":"示例sourceType","sourceId":1,"sourceProblemId":1,"sourceFormNo":"示例sourceFormNo","problemDesc":"示例problemDesc","riskLevel":1,"discoverPosition":"示例discoverPosition","lawArticle":"示例lawArticle","rectifyDeadline":"示例rectifyDeadline","requiredCompletionTime":"2026-04-26 08:30:00","receiverUnit":"示例receiverUnit","receiverName":"示例receiverName","issuerId":"示例issuerId","issuerName":"示例issuerName","issueDate":"2026-04-25","content":"示例content","replyNo":"示例replyNo","photoUrls":["http://xxx/1.jpg"],"signUrl":"http://xxx/1.jpg","constructionUnitSignatory":"示例constructionUnitSignatory","receiptDate":"2026-04-25","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "noticeNo": "示例noticeNo",
        "noticeType": "示例noticeType",
        "sourceType": "示例sourceType",
        "sourceId": 1,
        "sourceProblemId": 1,
        "sourceFormNo": "示例sourceFormNo",
        "problemDesc": "示例problemDesc",
        "riskLevel": 1,
        "discoverPosition": "示例discoverPosition",
        "lawArticle": "示例lawArticle",
        "rectifyDeadline": "示例rectifyDeadline",
        "requiredCompletionTime": "2026-04-26 08:30:00",
        "receiverUnit": "示例receiverUnit",
        "receiverName": "示例receiverName",
        "issuerId": "示例issuerId",
        "issuerName": "示例issuerName",
        "issueDate": "2026-04-25",
        "content": "示例content",
        "replyNo": "示例replyNo",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "signUrl": "http://xxx/1.jpg",
        "constructionUnitSignatory": "示例constructionUnitSignatory",
        "receiptDate": "2026-04-25",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_RECTIFY_NOTICE",
    "srcId": "1",
    "code": "RN202607000001",
    "status": "INSERT"
  }
}
```


---

## 9. DATA-IN-SUP-009 整改复查意见采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/rectify_review` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-009 |
| 实体类型 | `SUPERVISOR_RECTIFY_REVIEW` |
| 接口描述 | 整改完成后复查意见记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 复查意见 ID |
| projectCode | String | 是 | 项目编码 |
| noticeId | Long | 是 | 关联整改通知单 ID；无独立列，扩展写入 `hazard_desc` |
| replyNo | String | 否 | 回复单编号；扩展写入 `hazard_desc` |
| replyContent | String | 否 | 施工单位回复内容；扩展写入 `hazard_desc` |
| reviewResult | Integer | 是 | 复查结果：`0-不通过` `1-通过` `2-退回`；映射为复查结果 |
| reviewOpinion | String | 否 | 复查意见；与复查结果合并写入 `review_result` |
| reviewerId | String | 否 | 复查人 ID；映射为巡检人员编码 |
| reviewerName | String | 是 | 复查人姓名；映射为责任人姓名 |
| reviewDate | String | 是 | 复查日期；映射为整改完成时间 |
| photoUrls | Array[String] | 否 | 复查照片 |
| signUrl | String | 否 | 签字图片 URL；扩展写入 `hazard_desc` |
| receiptor | String | 否 | 签收人；扩展写入 `hazard_desc` |
| receiptDate | String | 否 | 签收日期；扩展写入 `hazard_desc` |
| status | Integer | 是 | 状态；映射为整改状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_RECTIFY_REVIEW` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/rectify_review' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","noticeId":1,"replyNo":"示例replyNo","replyContent":"示例replyContent","reviewResult":1,"reviewOpinion":"示例reviewOpinion","reviewerId":"示例reviewerId","reviewerName":"示例reviewerName","reviewDate":"2026-04-25","photoUrls":["http://xxx/1.jpg"],"signUrl":"http://xxx/1.jpg","receiptor":"示例receiptor","receiptDate":"2026-04-25","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "noticeId": 1,
        "replyNo": "示例replyNo",
        "replyContent": "示例replyContent",
        "reviewResult": 1,
        "reviewOpinion": "示例reviewOpinion",
        "reviewerId": "示例reviewerId",
        "reviewerName": "示例reviewerName",
        "reviewDate": "2026-04-25",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "signUrl": "http://xxx/1.jpg",
        "receiptor": "示例receiptor",
        "receiptDate": "2026-04-25",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_RECTIFY_REVIEW",
    "srcId": "1",
    "code": "RV202607000001",
    "status": "INSERT"
  }
}
```


---

## 10. DATA-IN-SUP-010 会议记录采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/meeting_record` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-010 |
| 实体类型 | `SUPERVISOR_MEETING` |
| 接口描述 | 监理例会、专题会议、第一次工地会议等 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 主键 ID |
| projectCode | String | 是 | 项目编码 |
| projectName | String | 否 | 工程项目名称；无独立列，扩展写入 `meeting_topic` |
| meetingMinutesNo | String | 否 | 会议纪要编号 |
| meetingPlace | String | 是 | 会议地点 |
| startTime | String | 是 | 会议开始时间 |
| endTime | String | 是 | 会议结束时间 |
| organizer | String | 否 | 组织单位 |
| hostId | String | 否 | 主持人 ID；映射为主持人编码 |
| hostName | String | 是 | 主持人姓名 |
| hostTitle | String | 否 | 主持人职位 |
| meetingTopic | String | 是 | 会议主题 |
| previousResolutionImplementation | String | 否 | 上次例会决议落实情况 |
| meetingContent | String | 否 | 本次会议主要内容 |
| contentSummary | String | 否 | 会议内容摘要（保留兼容）；合并写入 `meeting_content` |
| meetingResolution | String | 否 | 本次会议决议 |
| meetingText | String | 否 | 会议原文字段（AI 转写原始文本）；合并写入 `meeting_content` |
| participatingUnits | Array[String] | 否 | 参会单位 |
| participantList | Array[Object] | 否 | 参会人员列表（`userId`, `userName`, `unitName`, `unitType`） |
| compiler | String | 否 | 编制人 |
| reviewer | String | 否 | 审核人 |
| compileDate | String | 否 | 编制日期 |
| attachmentUrls | Array[String] | 否 | 会议纪要附件 |
| status | Integer | 否 | 状态：`0-待处理` `1-处理中` `2-已完成` |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_MEETING` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/meeting_record' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","projectName":"示例projectName","meetingMinutesNo":"示例meetingMinutesNo","meetingPlace":"示例meetingPlace","startTime":"2026-04-26 08:30:00","endTime":"2026-04-26 08:30:00","organizer":"示例organizer","hostId":"示例hostId","hostName":"示例hostName","hostTitle":"示例hostTitle","meetingTopic":"示例meetingTopic","previousResolutionImplementation":"示例previousResolutionImplementation","meetingContent":"示例meetingContent","contentSummary":"示例contentSummary","meetingResolution":"示例meetingResolution","meetingText":"示例meetingText","participatingUnits":[],"participantList":[],"compiler":"示例compiler","reviewer":"示例reviewer","compileDate":"2026-04-25","attachmentUrls":[],"status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "projectName": "示例projectName",
        "meetingMinutesNo": "示例meetingMinutesNo",
        "meetingPlace": "示例meetingPlace",
        "startTime": "2026-04-26 08:30:00",
        "endTime": "2026-04-26 08:30:00",
        "organizer": "示例organizer",
        "hostId": "示例hostId",
        "hostName": "示例hostName",
        "hostTitle": "示例hostTitle",
        "meetingTopic": "示例meetingTopic",
        "previousResolutionImplementation": "示例previousResolutionImplementation",
        "meetingContent": "示例meetingContent",
        "contentSummary": "示例contentSummary",
        "meetingResolution": "示例meetingResolution",
        "meetingText": "示例meetingText",
        "participatingUnits": [],
        "participantList": [],
        "compiler": "示例compiler",
        "reviewer": "示例reviewer",
        "compileDate": "2026-04-25",
        "attachmentUrls": [],
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_MEETING",
    "srcId": "1",
    "code": "SUPMT202607000001",
    "status": "INSERT"
  }
}
```


---

## 11. DATA-IN-SUP-011 人员履职采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/personnel_duty` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-011 |
| 实体类型 | `SUPERVISOR_PERSONNEL_DUTY` |
| 接口描述 | 监理人员履职行为记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| personnelId | String | 是 | 人员 ID；映射为 user_id |
| personnelName | String | 否 | 人员姓名 |
| dutyType | String | 是 | 履职类型：`PATROL` / `STATION` / `ACCEPTANCE` / `MEETING` / `OTHER`；映射为岗位类型 |
| dutyDate | String | 是 | 履职日期，格式 `yyyy-MM-dd`；无独立列，扩展写入 `remark` |
| dutyStartTime | String | 否 | 履职开始时间；扩展写入 `remark` |
| dutyEndTime | String | 否 | 履职结束时间；扩展写入 `remark` |
| dutyDuration | Integer | 否 | 履职时长（分钟）；扩展写入 `remark` |
| location | String | 否 | 履职地点；扩展写入 `remark` |
| longitude | BigDecimal | 否 | 经度；扩展写入 `remark` |
| latitude | BigDecimal | 否 | 纬度；扩展写入 `remark` |
| workContent | String | 否 | 工作内容；映射为权限范围/履职说明 |
| verificationMethod | String | 否 | 验证方式：`定位` / `拍照` / `签字`；映射为认定方式 |
| sourceType | String | 否 | 来源类型；扩展写入 `remark` |
| sourceId | Long | 否 | 来源记录 ID；扩展写入 `remark` |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_PERSONNEL_DUTY` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/personnel_duty' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","personnelId":"示例personnelId","personnelName":"示例personnelName","dutyType":"示例dutyType","dutyDate":"2026-04-25","dutyStartTime":"2026-04-26 08:30:00","dutyEndTime":"2026-04-26 08:30:00","dutyDuration":1,"location":"示例location","longitude":113.3245,"latitude":23.1291,"workContent":"示例workContent","verificationMethod":"示例verificationMethod","sourceType":"示例sourceType","sourceId":1,"createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "personnelId": "示例personnelId",
        "personnelName": "示例personnelName",
        "dutyType": "示例dutyType",
        "dutyDate": "2026-04-25",
        "dutyStartTime": "2026-04-26 08:30:00",
        "dutyEndTime": "2026-04-26 08:30:00",
        "dutyDuration": 1,
        "location": "示例location",
        "longitude": 113.3245,
        "latitude": 23.1291,
        "workContent": "示例workContent",
        "verificationMethod": "示例verificationMethod",
        "sourceType": "示例sourceType",
        "sourceId": 1,
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_PERSONNEL_DUTY",
    "srcId": "1",
    "code": "YYPT202607000001",
    "status": "INSERT"
  }
}
```


---

## 12. DATA-IN-SUP-012 材料进场验收采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/material_check` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-012 |
| 实体类型 | `SUPERVISOR_MATERIAL_CHECK` |
| 接口描述 | 监理参与的材料进场验收记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| materialName | String | 是 | 材料名称 |
| materialSpec | String | 否 | 材料规格型号；映射为材料规格 |
| materialBatch | String | 否 | 进场批次；映射为批次号 |
| brand | String | 否 | 品牌；无独立列，扩展写入 `remark` |
| manufacturer | String | 否 | 生产厂家 |
| supplier | String | 否 | 供应商 |
| quantity | BigDecimal | 否 | 进场数量 |
| unit | String | 否 | 单位；映射为数量单位 |
| arrivalDate | String | 否 | 进场日期；无日期列，以出厂日期近似承载 |
| checkDate | String | 是 | 验收日期；以记录创建时间近似承载 |
| materialUsageLocation | String | 否 | 使用部位；扩展写入 `remark` |
| certificateNo | String | 否 | 合格证编号；写入 JSONB `cert_files` 数组 |
| testReportNo | String | 否 | 检测报告编号；写入 JSONB `cert_files` 数组 |
| checkResult | Integer | 否 | 验收结果：`1-合格` `0-不合格` |
| checkReportUrl | String | 否 | 检测报告 URL；写入 JSONB `cert_files` 数组 |
| photoUrls | Array[String] | 否 | 现场照片 |
| checkerId | String | 否 | 验收人 ID；扩展写入 `remark` |
| checkerName | String | 是 | 验收人姓名；扩展写入 `remark` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_MATERIAL_CHECK` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/material_check' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","materialName":"示例materialName","materialSpec":"示例materialSpec","materialBatch":"示例materialBatch","brand":"示例brand","manufacturer":"示例manufacturer","supplier":"示例supplier","quantity":12.34,"unit":"示例unit","arrivalDate":"2026-04-25","checkDate":"2026-04-25","materialUsageLocation":"示例materialUsageLocation","certificateNo":"示例certificateNo","testReportNo":"示例testReportNo","checkResult":1,"checkReportUrl":"http://xxx/1.jpg","photoUrls":["http://xxx/1.jpg"],"checkerId":"示例checkerId","checkerName":"示例checkerName","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "materialName": "示例materialName",
        "materialSpec": "示例materialSpec",
        "materialBatch": "示例materialBatch",
        "brand": "示例brand",
        "manufacturer": "示例manufacturer",
        "supplier": "示例supplier",
        "quantity": 12.34,
        "unit": "示例unit",
        "arrivalDate": "2026-04-25",
        "checkDate": "2026-04-25",
        "materialUsageLocation": "示例materialUsageLocation",
        "certificateNo": "示例certificateNo",
        "testReportNo": "示例testReportNo",
        "checkResult": 1,
        "checkReportUrl": "http://xxx/1.jpg",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "checkerId": "示例checkerId",
        "checkerName": "示例checkerName",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_MATERIAL_CHECK",
    "srcId": "1",
    "code": "SUPMC202607000001",
    "status": "INSERT"
  }
}
```


---

## 13. DATA-IN-SUP-013 设备进场验收采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/equipment_check` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-013 |
| 实体类型 | `SUPERVISOR_EQUIPMENT_CHECK` |
| 接口描述 | 监理参与的设备进场验收记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID；作为主数据 `id` |
| projectCode | String | 是 | 项目编码；写入 `ods_yypt_project_equipment_inc` |
| equipmentName | String | 是 | 设备名称；写入 `ods_yypt_equipment_inc` |
| equipmentModel | String | 否 | 设备型号；映射为规格型号 |
| equipmentNo | String | 否 | 设备编号；写入 `ods_yypt_equipment_inc` |
| manufacturer | String | 否 | 生产厂家；写入 `ods_yypt_equipment_inc` |
| checkDate | String | 是 | 验收日期；以购置日期近似承载 |
| checkResult | Integer | 否 | 验收结果：`1-合格` `0-不合格`；映射为设备状态 |
| certificateUrls | Array[String] | 否 | 合格证 / 检测报告 URL；优先写入 `verify_cert_no`，超长部分写入 `remark` |
| photoUrls | Array[String] | 否 | 现场照片；以文本摘要扩展写入 `remark` |
| checkerId | String | 否 | 验收人 ID；映射为保管人电话字段 |
| checkerName | String | 是 | 验收人姓名；映射为保管人姓名 |
| status | Integer | 是 | 状态；映射为记录状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_EQUIPMENT_CHECK` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/equipment_check' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","equipmentName":"示例equipmentName","equipmentModel":"示例equipmentModel","equipmentNo":"示例equipmentNo","manufacturer":"示例manufacturer","checkDate":"2026-04-25","checkResult":1,"certificateUrls":[],"photoUrls":["http://xxx/1.jpg"],"checkerId":"示例checkerId","checkerName":"示例checkerName","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "equipmentName": "示例equipmentName",
        "equipmentModel": "示例equipmentModel",
        "equipmentNo": "示例equipmentNo",
        "manufacturer": "示例manufacturer",
        "checkDate": "2026-04-25",
        "checkResult": 1,
        "certificateUrls": [],
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "checkerId": "示例checkerId",
        "checkerName": "示例checkerName",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_EQUIPMENT_CHECK",
    "srcId": "1",
    "code": "EQP202607000001",
    "status": "INSERT"
  }
}
```


---

## 14. DATA-IN-SUP-014 工程指令采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/project_instruction` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-014 |
| 实体类型 | `SUPERVISOR_INSTRUCTION` |
| 接口描述 | 开工令、暂停令、复工令等工程指令 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 指令 ID |
| projectCode | String | 是 | 项目编码 |
| instructionType | String | 是 | 指令类型，枚举见 6.2：`START` / `SUSPEND` / `RESUME` / `OTHER` |
| instructionNo | String | 是 | 指令编号 |
| issuerId | String | 否 | 签发人 ID；映射为签发人编码 |
| issuerName | String | 是 | 签发人姓名 |
| issueDate | String | 是 | 签发日期 |
| content | String | 是 | 指令内容 |
| basis | String | 否 | 签发依据；合并写入 `instruction_content` |
| receiverUnitId | String | 否 | 接收单位 ID；映射为接收企业编码 |
| receiverUnitName | String | 否 | 接收单位名称 |
| effectiveDate | String | 否 | 生效日期 |
| suspensionReason | String | 否 | 暂停原因（暂停令必填）；合并写入 `instruction_content` |
| suspensionLocation | String | 否 | 暂停部位（暂停令）；合并写入 `instruction_content` |
| rectificationRequirements | String | 否 | 整改要求（暂停令）；合并写入 `instruction_content` |
| attachmentUrls | Array[String] | 否 | 附件 URL；写入 JSONB `photo_urls` |
| signUrl | String | 否 | 签章 URL；扩展写入 `instruction_content` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_INSTRUCTION` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/project_instruction' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","instructionType":"示例instructionType","instructionNo":"示例instructionNo","issuerId":"示例issuerId","issuerName":"示例issuerName","issueDate":"2026-04-25","content":"示例content","basis":"示例basis","receiverUnitId":"示例receiverUnitId","receiverUnitName":"示例receiverUnitName","effectiveDate":"2026-04-25","suspensionReason":"示例suspensionReason","suspensionLocation":"示例suspensionLocation","rectificationRequirements":"示例rectificationRequirements","attachmentUrls":[],"signUrl":"http://xxx/1.jpg","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "instructionType": "示例instructionType",
        "instructionNo": "示例instructionNo",
        "issuerId": "示例issuerId",
        "issuerName": "示例issuerName",
        "issueDate": "2026-04-25",
        "content": "示例content",
        "basis": "示例basis",
        "receiverUnitId": "示例receiverUnitId",
        "receiverUnitName": "示例receiverUnitName",
        "effectiveDate": "2026-04-25",
        "suspensionReason": "示例suspensionReason",
        "suspensionLocation": "示例suspensionLocation",
        "rectificationRequirements": "示例rectificationRequirements",
        "attachmentUrls": [],
        "signUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_INSTRUCTION",
    "srcId": "1",
    "code": "SUPI202607000001",
    "status": "INSERT"
  }
}
```


---

## 15. DATA-IN-SUP-015 班前活动记录采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/pre_shift_record` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-015 |
| 实体类型 | `SUPERVISOR_PRE_SHIFT` |
| 接口描述 | 施工单位班前安全活动监理监督记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| activityDate | String | 是 | 活动日期；映射为教育日期 |
| teamName | String | 否 | 班组名称；扩展写入 `content` |
| workArea | String | 否 | 作业区域；映射为教育地点 |
| workContent | String | 否 | 作业内容；合并写入 `content` |
| participantCount | Integer | 否 | 参与人数 |
| activityContent | String | 否 | 班前活动内容；合并写入 `content` |
| riskNotice | String | 否 | 风险告知；合并写入 `content` |
| photoUrls | Array[String] | 否 | 活动照片 |
| signUrl | String | 否 | 签字图片 URL；映射为签到表 URL |
| supervisorId | String | 否 | 监督监理 ID；映射为组织人编码 |
| supervisorName | String | 否 | 监督监理姓名；扩展写入 `content` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_PRE_SHIFT` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/pre_shift_record' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","activityDate":"2026-04-25","teamName":"示例teamName","workArea":"示例workArea","workContent":"示例workContent","participantCount":1,"activityContent":"示例activityContent","riskNotice":"示例riskNotice","photoUrls":["http://xxx/1.jpg"],"signUrl":"http://xxx/1.jpg","supervisorId":"示例supervisorId","supervisorName":"示例supervisorName","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "activityDate": "2026-04-25",
        "teamName": "示例teamName",
        "workArea": "示例workArea",
        "workContent": "示例workContent",
        "participantCount": 1,
        "activityContent": "示例activityContent",
        "riskNotice": "示例riskNotice",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "signUrl": "http://xxx/1.jpg",
        "supervisorId": "示例supervisorId",
        "supervisorName": "示例supervisorName",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_PRE_SHIFT",
    "srcId": "1",
    "code": "EDU202607000001",
    "status": "INSERT"
  }
}
```


---

## 16. DATA-IN-SUP-016 监理机构人员信息采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/personnel_info` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-016 |
| 实体类型 | `SUPERVISOR_PERSONNEL` |
| 接口描述 | 总监任命、人员变更、授权书、驻场通知、机构审查等 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| formNo | String | 否 | 表单编号；无独立列，扩展写入 `remark` |
| formType | String | 是 | 表单类型，枚举见 6.2 人员变更类型：`APPOINTMENT` / `CHANGE` / `AUTHORIZATION` / `PRESENCE_NOTICE` / `PRESENCE_ADJUST` / `REVIEW`；扩展写入 `remark` |
| personnelType | String | 否 | 人员岗位类型；映射为岗位类型 |
| personnelName | String | 是 | 人员姓名 |
| personnelId | String | 否 | 人员 ID；映射为 user_id |
| idCardNo | String | 否 | 身份证号 |
| registrationCertificateNo | String | 否 | 注册证书号；映射为执业证书编号 |
| qualificationCertificateNo | String | 否 | 资格证书号；无独立列，首条写入 `certificate_type`，多条扩展写入 `remark` |
| appointingUnit | String | 否 | 任命单位；映射为企业编码 |
| appointmentDate | String | 否 | 任命日期；映射为入场日期 |
| authorizationScope | String | 否 | 授权范围；映射为权限范围描述 |
| changeReason | String | 否 | 变更原因；扩展写入 `remark` |
| effectiveDate | String | 否 | 生效日期；映射为分配时间 |
| originalPersonnelName | String | 否 | 原人员姓名（变更场景）；扩展写入 `remark` |
| attachmentUrls | Array[String] | 否 | 附件 / 证明材料；首条 URL 写入 `certificate_file`，多条扩展写入 `remark` |
| signUrl | String | 否 | 签章 URL；扩展写入 `remark` |
| status | Integer | 是 | 状态；映射为绑定状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_PERSONNEL` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/personnel_info' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","formNo":"示例formNo","formType":"示例formType","personnelType":"示例personnelType","personnelName":"示例personnelName","personnelId":"示例personnelId","idCardNo":"示例idCardNo","registrationCertificateNo":"示例registrationCertificateNo","qualificationCertificateNo":"示例qualificationCertificateNo","appointingUnit":"示例appointingUnit","appointmentDate":"2026-04-25","authorizationScope":"示例authorizationScope","changeReason":"示例changeReason","effectiveDate":"2026-04-25","originalPersonnelName":"示例originalPersonnelName","attachmentUrls":[],"signUrl":"http://xxx/1.jpg","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "formNo": "示例formNo",
        "formType": "示例formType",
        "personnelType": "示例personnelType",
        "personnelName": "示例personnelName",
        "personnelId": "示例personnelId",
        "idCardNo": "示例idCardNo",
        "registrationCertificateNo": "示例registrationCertificateNo",
        "qualificationCertificateNo": "示例qualificationCertificateNo",
        "appointingUnit": "示例appointingUnit",
        "appointmentDate": "2026-04-25",
        "authorizationScope": "示例authorizationScope",
        "changeReason": "示例changeReason",
        "effectiveDate": "2026-04-25",
        "originalPersonnelName": "示例originalPersonnelName",
        "attachmentUrls": [],
        "signUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_PERSONNEL",
    "srcId": "1",
    "code": "YYPT202607000001",
    "status": "INSERT"
  }
}
```


---

## 17. DATA-IN-SUP-017 监理规划/实施细则采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/supervisor_plan` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-017 |
| 实体类型 | `SUPERVISOR_PLAN` |
| 接口描述 | 监理规划与各专业工程监理实施细则 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| planNo | String | 否 | 规划/细则编号 |
| planType | String | 是 | 计划类型，枚举见 6.2；物理表存储为 `PLAN` / `DETAIL`，推送值 `SUPERVISION_PLAN` / `IMPLEMENTATION_RULE` 需转换 |
| planName | String | 是 | 规划/细则名称 |
| specialtyName | String | 否 | 专业工程名称（细则时必填）；无独立列，合并写入 `plan_content` |
| preparationBasis | String | 否 | 编制依据；合并写入 `plan_content` |
| supervisionScope | String | 否 | 监理范围；合并写入 `plan_content` |
| keyPoints | String | 否 | 监理工作重点；合并写入 `plan_content` |
| controlMeasures | String | 否 | 控制措施；合并写入 `plan_content` |
| preparationDate | String | 否 | 编制日期 |
| compiler | String | 否 | 编制人；映射为编制人编码 |
| approver | String | 否 | 审批人；映射为审批人编码 |
| approvalDate | String | 否 | 审批日期 |
| attachmentUrls | Array[String] | 否 | 附件 URL；首条 URL 写入 `plan_file_url`，多条以 JSON 摘要写入 `plan_content` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_PLAN` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/supervisor_plan' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","planNo":"示例planNo","planType":"示例planType","planName":"示例planName","specialtyName":"示例specialtyName","preparationBasis":"示例preparationBasis","supervisionScope":"示例supervisionScope","keyPoints":"示例keyPoints","controlMeasures":"示例controlMeasures","preparationDate":"2026-04-25","compiler":"示例compiler","approver":"示例approver","approvalDate":"2026-04-25","attachmentUrls":[],"status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "planNo": "示例planNo",
        "planType": "示例planType",
        "planName": "示例planName",
        "specialtyName": "示例specialtyName",
        "preparationBasis": "示例preparationBasis",
        "supervisionScope": "示例supervisionScope",
        "keyPoints": "示例keyPoints",
        "controlMeasures": "示例controlMeasures",
        "preparationDate": "2026-04-25",
        "compiler": "示例compiler",
        "approver": "示例approver",
        "approvalDate": "2026-04-25",
        "attachmentUrls": [],
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_PLAN",
    "srcId": "1",
    "code": "SUPP202607000001",
    "status": "INSERT"
  }
}
```


---

## 18. DATA-IN-SUP-018 工程变更采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/project_change` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-018 |
| 实体类型 | `SUPERVISOR_CHANGE` |
| 接口描述 | 工程变更单及工程变更管理台账 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| changeOrderNo | String | 是 | 变更单编号；映射为变更编号 |
| changeCategory | String | 是 | 变更类别，枚举见 6.2：`DESIGN` / `CONSTRUCTION` / `OWNER` / `REGULATION` / `OTHER` |
| changeReason | String | 否 | 变更原因 |
| changeContent | String | 是 | 变更内容 |
| changeLocation | String | 否 | 变更部位；无独立列，合并写入 `change_content` |
| quantityChange | String | 否 | 工程量变化；无独立列，合并写入 `change_content` |
| costChange | BigDecimal | 否 | 费用变化（元）；物理表单位为万元，入仓时除以 10,000 |
| scheduleImpact | String | 否 | 工期影响；可解析天数时写入 `duration_change_days`，否则合并写入 `change_content` |
| supervisionOpinion | String | 否 | 监理意见；映射为审查结论 |
| designOpinion | String | 否 | 设计单位意见（设计变更时建议必填）；合并写入 `review_conclusion` / `change_content` |
| constructionUnitOpinion | String | 否 | 施工单位意见；合并写入 `change_content` |
| constructionOwnerOpinion | String | 否 | 建设单位意见；合并写入 `change_content` |
| approvalResult | Integer | 否 | 审批结果：`0-不同意` `1-同意`；转换为文本合并写入 `review_conclusion` |
| attachmentUrls | Array[String] | 否 | 附件 URL；JSONB 数组 |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_CHANGE` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/project_change' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","changeOrderNo":"示例changeOrderNo","changeCategory":"示例changeCategory","changeReason":"示例changeReason","changeContent":"示例changeContent","changeLocation":"示例changeLocation","quantityChange":"示例quantityChange","costChange":12.34,"scheduleImpact":"示例scheduleImpact","supervisionOpinion":"示例supervisionOpinion","designOpinion":"示例designOpinion","constructionUnitOpinion":"示例constructionUnitOpinion","constructionOwnerOpinion":"示例constructionOwnerOpinion","approvalResult":1,"attachmentUrls":[],"status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "changeOrderNo": "示例changeOrderNo",
        "changeCategory": "示例changeCategory",
        "changeReason": "示例changeReason",
        "changeContent": "示例changeContent",
        "changeLocation": "示例changeLocation",
        "quantityChange": "示例quantityChange",
        "costChange": 12.34,
        "scheduleImpact": "示例scheduleImpact",
        "supervisionOpinion": "示例supervisionOpinion",
        "designOpinion": "示例designOpinion",
        "constructionUnitOpinion": "示例constructionUnitOpinion",
        "constructionOwnerOpinion": "示例constructionOwnerOpinion",
        "approvalResult": 1,
        "attachmentUrls": [],
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_CHANGE",
    "srcId": "1",
    "code": "SUPC202607000001",
    "status": "INSERT"
  }
}
```


---

## 19. DATA-IN-SUP-019 监理报告/总结/评估采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/supervisor_report` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-019 |
| 实体类型 | `SUPERVISOR_REPORT` |
| 接口描述 | 监理报告、质量评估报告、监理工作总结、档案移交目录等归档类文件 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| reportNo | String | 否 | 报告/总结编号 |
| reportType | String | 是 | 报告类型，枚举见 6.2 |
| reportPeriod | String | 否 | 报告期，如 `2026-05` / `2026-W20`；可解析起止时写入日期列，否则合并写入 `report_content` |
| projectOverview | String | 否 | 工程概况；合并写入 `report_content` |
| participatingUnits | String | 否 | 参建单位；合并写入 `report_content` |
| supervisionScope | String | 否 | 监理范围；合并写入 `report_content` |
| supervisionBasis | String | 否 | 监理依据；合并写入 `report_content` |
| projectProgress | String | 否 | 工程进度情况；合并写入 `report_content` |
| supervisionWork | String | 否 | 监理工作；合并写入 `report_content` |
| qualityStatus | String | 否 | 质量状况；合并写入 `report_content` |
| safetyStatus | String | 否 | 安全状况；合并写入 `report_content` |
| qualityIssues | String | 否 | 质量问题；合并写入 `report_content` |
| safetyIssues | String | 否 | 安全问题；合并写入 `report_content` |
| qualityControlDocuments | String | 否 | 质量控制资料；合并写入 `report_content` |
| safetyFunctionTest | String | 否 | 安全功能检验；合并写入 `report_content` |
| investmentControl | String | 否 | 投资控制；合并写入 `report_content` |
| progressControl | String | 否 | 进度控制；合并写入 `report_content` |
| contractManagement | String | 否 | 合同管理；合并写入 `report_content` |
| informationManagement | String | 否 | 信息管理；合并写入 `report_content` |
| coordination | String | 否 | 协调工作；合并写入 `report_content` |
| problemsSuggestions | String | 否 | 问题与建议；合并写入 `report_content` |
| nextPhasePlan | String | 否 | 下阶段计划；合并写入 `report_content` |
| conclusion | String | 否 | 结论；合并写入 `report_content` |
| qualityAssessmentConclusion | String | 否 | 质量评估结论；合并写入 `report_content` |
| fileList | Array[Object] | 否 | 档案移交文件列表（`serialNo`, `fileTitle`, `textMaterial`, `drawingMaterial`, `other`, `remarks`）；以 JSON 摘要写入 `report_content` |
| transferDate | String | 否 | 移交日期；映射为报告日期 |
| receiver | String | 否 | 接收人；无独立列，扩展写入 `report_content` |
| compiler | String | 否 | 编制人；映射为编制人编码 |
| reviewer | String | 否 | 审核人；映射为审核人编码 |
| attachmentUrls | Array[String] | 否 | 附件 URL；JSONB 数组 |
| signUrl | String | 否 | 签章 URL；首条 URL 写入 `report_file_url`，否则扩展写入 `report_content` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_REPORT` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/supervisor_report' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","reportNo":"示例reportNo","reportType":"示例reportType","reportPeriod":"示例reportPeriod","projectOverview":"示例projectOverview","participatingUnits":"示例participatingUnits","supervisionScope":"示例supervisionScope","supervisionBasis":"示例supervisionBasis","projectProgress":"示例projectProgress","supervisionWork":"示例supervisionWork","qualityStatus":"进行中","safetyStatus":"进行中","qualityIssues":"示例qualityIssues","safetyIssues":"示例safetyIssues","qualityControlDocuments":"示例qualityControlDocuments","safetyFunctionTest":"示例safetyFunctionTest","investmentControl":"示例investmentControl","progressControl":"示例progressControl","contractManagement":"示例contractManagement","informationManagement":"示例informationManagement","coordination":"示例coordination","problemsSuggestions":"示例problemsSuggestions","nextPhasePlan":"示例nextPhasePlan","conclusion":"示例conclusion","qualityAssessmentConclusion":"示例qualityAssessmentConclusion","fileList":"http://xxx/1.jpg","transferDate":"2026-04-25","receiver":"示例receiver","compiler":"示例compiler","reviewer":"示例reviewer","attachmentUrls":[],"signUrl":"http://xxx/1.jpg","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "reportNo": "示例reportNo",
        "reportType": "示例reportType",
        "reportPeriod": "示例reportPeriod",
        "projectOverview": "示例projectOverview",
        "participatingUnits": "示例participatingUnits",
        "supervisionScope": "示例supervisionScope",
        "supervisionBasis": "示例supervisionBasis",
        "projectProgress": "示例projectProgress",
        "supervisionWork": "示例supervisionWork",
        "qualityStatus": "进行中",
        "safetyStatus": "进行中",
        "qualityIssues": "示例qualityIssues",
        "safetyIssues": "示例safetyIssues",
        "qualityControlDocuments": "示例qualityControlDocuments",
        "safetyFunctionTest": "示例safetyFunctionTest",
        "investmentControl": "示例investmentControl",
        "progressControl": "示例progressControl",
        "contractManagement": "示例contractManagement",
        "informationManagement": "示例informationManagement",
        "coordination": "示例coordination",
        "problemsSuggestions": "示例problemsSuggestions",
        "nextPhasePlan": "示例nextPhasePlan",
        "conclusion": "示例conclusion",
        "qualityAssessmentConclusion": "示例qualityAssessmentConclusion",
        "fileList": "http://xxx/1.jpg",
        "transferDate": "2026-04-25",
        "receiver": "示例receiver",
        "compiler": "示例compiler",
        "reviewer": "示例reviewer",
        "attachmentUrls": [],
        "signUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_REPORT",
    "srcId": "1",
    "code": "SUPR202607000001",
    "status": "INSERT"
  }
}
```


---

## 20. DATA-IN-SUP-020 监理联系单/其他用表采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/contact_record` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-020 |
| 实体类型 | `SUPERVISOR_CONTACT` |
| 接口描述 | 监理工作联系单及其他兜底监理用表 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| formNo | String | 是 | 表单编号；映射为联系单编号 |
| formType | String | 是 | 表单类型，枚举见 6.2；物理表枚举为 `联系单` / `备忘录` / `计划` / `台账` / `登记` / `会审` / `交底`，推送值需转换 |
| compileDate | String | 是 | 编制日期；映射为签发日期 |
| compiler | String | 是 | 编制人；映射为发送人编码 |
| mainContent | String | 是 | 主要内容；映射为联系内容 |
| recipient | String | 否 | 接收单位/人；映射为接收单位 |
| receiptDate | String | 否 | 签收日期；无独立列，扩展写入 `contact_content` |
| receiptor | String | 否 | 签收人；无签收人姓名列，以编码近似承载，否则扩展写入 `contact_content` |
| attachmentUrls | Array[String] | 否 | 附件 URL；JSONB 数组 |
| signUrl | String | 否 | 签章 URL；扩展写入 `contact_content` |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_CONTACT` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/contact_record' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","formNo":"示例formNo","formType":"示例formType","compileDate":"2026-04-25","compiler":"示例compiler","mainContent":"示例mainContent","recipient":"示例recipient","receiptDate":"2026-04-25","receiptor":"示例receiptor","attachmentUrls":[],"signUrl":"http://xxx/1.jpg","status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "formNo": "示例formNo",
        "formType": "示例formType",
        "compileDate": "2026-04-25",
        "compiler": "示例compiler",
        "mainContent": "示例mainContent",
        "recipient": "示例recipient",
        "receiptDate": "2026-04-25",
        "receiptor": "示例receiptor",
        "attachmentUrls": [],
        "signUrl": "http://xxx/1.jpg",
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_CONTACT",
    "srcId": "1",
    "code": "SUPCT202607000001",
    "status": "INSERT"
  }
}
```


---

## 21. DATA-IN-SUP-021 见证取样采集

### 接口说明

| 项目 | 内容 |
|------|------|
| 请求方式 | POST |
| 接口地址 | `POST http://{ip:port}/tenantgz/e-api/ods/push/witness_sampling` |
| Content-Type | `application/json` |
| 接口编码 | DATA-IN-SUP-021 |
| 实体类型 | `SUPERVISOR_WITNESS_SAMPLING` |
| 接口描述 | 监理见证的材料/试件取样送检记录 |

### 请求头

| 参数名 | 必填 | 说明 |
|--------|------|------|
| Authorization | 是 | Bearer Token |
| appCode | 是 | 应用注册的编码数值 |
| X-Data-Source | 是 | 数据来源，固定为：jlt |

### 请求参数（Body）

请求体格式为 `{"data": {...}}`，`data` 对象字段说明如下：

| 字段名 | 类型 | 必填 | 说明 |
|--------|------|------|------|
| id | Long | 是 | 记录 ID |
| projectCode | String | 是 | 项目编码 |
| sampleNo | String | 是 | 样品编号；映射为见证取样编号 |
| sampleName | String | 是 | 样品名称；映射为材料名称 |
| sampleSpec | String | 否 | 样品规格；映射为材料规格 |
| sampleQuantity | BigDecimal | 否 | 样品数量；映射为取样数量 |
| unit | String | 否 | 单位；映射为数量单位 |
| samplingLocation | String | 否 | 取样部位；映射为取样地点 |
| samplingDate | String | 是 | 取样日期 |
| witnessPersonId | String | 否 | 见证人 ID；映射为见证人编码 |
| witnessPerson | String | 是 | 见证人姓名 |
| testReportNo | String | 否 | 检测报告编号 |
| testResult | Integer | 否 | 检测结果：`1-合格` `0-不合格`；物理表为 VARCHAR，入仓时转换为文本 |
| testReportUrl | String | 否 | 检测报告 URL |
| photoUrls | Array[String] | 否 | 取样照片；JSONB 数组 |
| status | Integer | 是 | 状态 |
| createdTime | String | 是 | 创建时间 |
| updatedTime | String | 是 | 更新时间 |

### 响应参数

| 字段名 | 类型 | 说明 |
|--------|------|------|
| code | Integer | 状态码 |
| msg | String | 提示信息 |
| data | Object | 推送结果详情 |
| data.entityType | String | 实体类型，如 `SUPERVISOR_WITNESS_SAMPLING` |
| data.srcId | String | 源系统原始ID |
| data.code | String | 数据中台编码 |
| data.status | String | 处理状态：INSERT-全新插入，UPDATE-已有更新，DUPLICATE_INSERT-业务主键重复但PG插入，DUPLICATE_UPDATE-业务主键重复且PG更新 |

### 请求示例

#### cURL

```bash
curl -X POST 'http://{ip:port}/tenantgz/e-api/ods/push/witness_sampling' \\
  -H 'Authorization: Bearer <your_token>' \\
  -H 'Content-Type: application/json' \\
  -H 'X-Data-Source: jlt' \\
  -H 'appCode: abc-aaa' \\
  -d '{"data":{"id":1,"projectCode":"PRJ202600000854","sampleNo":"示例sampleNo","sampleName":"示例sampleName","sampleSpec":"示例sampleSpec","sampleQuantity":12.34,"unit":"示例unit","samplingLocation":"示例samplingLocation","samplingDate":"2026-04-25","witnessPersonId":"示例witnessPersonId","witnessPerson":"示例witnessPerson","testReportNo":"示例testReportNo","testResult":1,"testReportUrl":"http://xxx/1.jpg","photoUrls":["http://xxx/1.jpg"],"status":"进行中","createdTime":"2026-04-26 08:30:00","updatedTime":"2026-04-26 08:30:00"}}'
```

#### JSON Body

```json
{
    "data": {
        "id": 1,
        "projectCode": "PRJ202600000854",
        "sampleNo": "示例sampleNo",
        "sampleName": "示例sampleName",
        "sampleSpec": "示例sampleSpec",
        "sampleQuantity": 12.34,
        "unit": "示例unit",
        "samplingLocation": "示例samplingLocation",
        "samplingDate": "2026-04-25",
        "witnessPersonId": "示例witnessPersonId",
        "witnessPerson": "示例witnessPerson",
        "testReportNo": "示例testReportNo",
        "testResult": 1,
        "testReportUrl": "http://xxx/1.jpg",
        "photoUrls": [
            "http://xxx/1.jpg"
        ],
        "status": "进行中",
        "createdTime": "2026-04-26 08:30:00",
        "updatedTime": "2026-04-26 08:30:00"
    }
}
```

### 响应示例

```json
{
  "code": 0,
  "msg": "操作成功",
  "data": {
    "entityType": "SUPERVISOR_WITNESS_SAMPLING",
    "srcId": "1",
    "code": "SUPWS202607000001",
    "status": "INSERT"
  }
}
```

