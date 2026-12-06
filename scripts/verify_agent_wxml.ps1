# Agent 页面 WXML/WXSS 编译校验。
# 用法：pwsh -File scripts/verify_agent_wxml.ps1
# 依赖微信开发者工具安装目录内的 wcc.exe/wcsc.exe。
$ErrorActionPreference = "Stop"
$pageDir = Join-Path $PSScriptRoot "..\wechat-miniprogram\miniprogram\pages\agent"
$wcc = Get-ChildItem "C:\Program Files (x86)\Tencent\*\resources\app.asar.unpacked\node_modules\wcc-exec\wcc.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName
$wcsc = Get-ChildItem "C:\Program Files (x86)\Tencent\*\resources\app.asar.unpacked\node_modules\wcc-exec\wcsc.exe" -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty FullName

foreach ($tool in @($wcc, $wcsc)) {
  if (-not (Test-Path $tool)) {
    Write-Error "compiler not found: $tool"
    exit 2
  }
}

Push-Location $pageDir
try {
  & $wcc -d index.wxml > $null 2>&1
  if ($LASTEXITCODE -ne 0) {
    Write-Error "wcc failed for pages/agent/index.wxml"
    exit 1
  }
  & $wcsc -d index.wxss > $null 2>&1
  if ($LASTEXITCODE -ne 0) {
    Write-Error "wcsc failed for pages/agent/index.wxss"
    exit 1
  }
  Write-Host "agent wxml/wxss compile OK"
} finally {
  Pop-Location
}
