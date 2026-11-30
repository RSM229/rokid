-- 2026-11-27 穗建通推送「上游编码」映射（整改回复类接口挂靠通知单/隐患记录）。
-- 新表由 db.init_db 的 create_all 直接建，本文件供「应用账号无权 CREATE」的
-- 共享只读库环境显式执行；重复执行用 IF NOT EXISTS，安全。

CREATE TABLE IF NOT EXISTS szcj_external_codes (
  id INT NOT NULL AUTO_INCREMENT,
  record_id INT NOT NULL,
  field_name VARCHAR(32) NOT NULL,
  code VARCHAR(64) NOT NULL,
  source VARCHAR(16) NOT NULL DEFAULT 'PUSH',
  created_at DATETIME NOT NULL,
  PRIMARY KEY (id),
  UNIQUE KEY uq_szcj_external_code_record_field_code (record_id, field_name, code),
  KEY ix_szcj_external_codes_record (record_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
