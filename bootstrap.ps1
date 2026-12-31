$ErrorActionPreference = 'Stop'

$repoRoot   = $PSScriptRoot
$configRoot = Join-Path $env:USERPROFILE '.gemini\config'
$utf8NoBom  = [System.Text.UTF8Encoding]::new($false)

New-Item -ItemType Directory -Path $configRoot -Force | Out-Null

# 1. Install workflow-guardrails plugin (replace managed plugin dir only)
$pluginSrc = Join-Path $repoRoot 'plugins\workflow-guardrails'
$pluginDst = Join-Path $configRoot 'plugins\workflow-guardrails'
New-Item -ItemType Directory -Path (Split-Path $pluginDst -Parent) -Force | Out-Null
if (Test-Path -LiteralPath $pluginDst) {
  Remove-Item -LiteralPath $pluginDst -Recurse -Force
}
Copy-Item -LiteralPath $pluginSrc -Destination $pluginDst -Recurse -Force
Write-Host "Installed plugin: $pluginDst"

# 2. Install managed skills (leave all other skills and skill-packs untouched)
$skillsRootDst = Join-Path $configRoot 'skills'
New-Item -ItemType Directory -Path $skillsRootDst -Force | Out-Null
$skillDirs = Get-ChildItem -LiteralPath (Join-Path $repoRoot 'skills') -Directory
foreach ($dir in $skillDirs) {
  $dst = Join-Path $skillsRootDst $dir.Name
  if (Test-Path -LiteralPath $dst) {
    Remove-Item -LiteralPath $dst -Recurse -Force
  }
  Copy-Item -LiteralPath $dir.FullName -Destination $dst -Recurse -Force
  Write-Host "Installed skill: $dst"
}

# 3. Install blind-review workflow
$wfSrc = Join-Path $repoRoot 'workflows\blind-review'
$wfDst = Join-Path $configRoot 'workflows\blind-review'
New-Item -ItemType Directory -Path (Split-Path $wfDst -Parent) -Force | Out-Null
if (Test-Path -LiteralPath $wfDst) {
  Remove-Item -LiteralPath $wfDst -Recurse -Force
}
Copy-Item -LiteralPath $wfSrc -Destination $wfDst -Recurse -Force
Write-Host "Installed workflow: $wfDst"

# 4. Expand portable workflow path inside installed blind-review/SKILL.md
$homeForward = $env:USERPROFILE.Replace('\', '/')
$installedWfPath = "$homeForward/.gemini/config/workflows/blind-review/workflow.py"
$installedSkillMd = Join-Path $configRoot 'skills\blind-review\SKILL.md'
if (Test-Path -LiteralPath $installedSkillMd) {
  $content = Get-Content -LiteralPath $installedSkillMd -Raw
  $updated = $content.Replace('~/.gemini/config/workflows/blind-review/workflow.py', $installedWfPath)
  [System.IO.File]::WriteAllText($installedSkillMd, $updated, $utf8NoBom)
  Write-Host "Expanded ScriptPath in: $installedSkillMd"
}

# 5. Install stack.ps1
$stackDst = Join-Path $configRoot 'stack.ps1'
Copy-Item -LiteralPath (Join-Path $repoRoot 'stack.ps1') -Destination $stackDst -Force
Write-Host "Installed stack switcher: $stackDst"

# 6. Seed mcp_packs.json only if absent (never overwrite user's existing config)
$mcpPacksDst = Join-Path $configRoot 'mcp_packs.json'
if (-not (Test-Path -LiteralPath $mcpPacksDst)) {
  Copy-Item -LiteralPath (Join-Path $repoRoot 'mcp_packs.example.json') -Destination $mcpPacksDst -Force
  Write-Host "Seeded example MCP packs: $mcpPacksDst"
} else {
  Write-Host "Kept existing: $mcpPacksDst"
}

# 7. Verify installed plugin hooks via fault-injection test suite
Push-Location $pluginDst
try {
  & py tests/test_hooks_fault_injection.py
  if ($LASTEXITCODE -ne 0) {
    throw "Fault-injection test suite failed (exit $LASTEXITCODE)"
  }
} finally {
  Pop-Location
}

Write-Host 'Cake Stack bootstrap complete.'
