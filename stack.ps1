param(
  [Parameter(Position = 0)]
  [ValidateSet('status', 'minimal', 'web', 'bio', 'ai', 'docs', '3d', 'games', 'all', 'attach-skills')]
  [string]$Command = 'status',

  [Parameter(Position = 1)]
  [string]$RepoPath,

  [Parameter(Position = 2)]
  [ValidateSet('web', 'streamlit')]
  [string]$Preset
)

$ErrorActionPreference = 'Stop'

$configRoot      = Join-Path $env:USERPROFILE '.gemini\config'
$mcpConfigPath   = Join-Path $configRoot 'mcp_config.json'
$mcpPacksPath    = Join-Path $configRoot 'mcp_packs.json'
$mcpLocalPath    = Join-Path $configRoot 'mcp_packs.local.json'
$globalSkillsDir = Join-Path $configRoot 'skills'
$agentsSkillsDir = Join-Path $env:USERPROFILE '.agents\skills'
$packsDir        = Join-Path $configRoot 'skill-packs'
$utf8NoBom       = [System.Text.UTF8Encoding]::new($false)

$domainPlugins = @(
  'chemistry',
  'chrome-devtools-plugin',
  'gdocs',
  'gdrive',
  'gemini-api',
  'genomics',
  'science-overview',
  'scientific-literature',
  'structural-biology'
)

$stacks = @{
  web  = @('chrome-devtools-plugin')
  bio  = @('chemistry', 'genomics', 'structural-biology', 'scientific-literature', 'science-overview')
  ai   = @('gemini-api')
  docs = @('gdocs', 'gdrive')
  all  = $domainPlugins
}

$skillPresets = @{
  web = @(
    'antislop',
    'antislop-code',
    'antislop-copywriting',
    'antislop-human',
    'antislop-layoutmobile',
    'antislop-ui',
    'banner-design',
    'brand',
    'design',
    'design-system',
    'slides',
    'ui-styling',
    'ui-ux-pro-max'
  )
  streamlit = @('developing-with-streamlit')
}

function Write-JsonNoBom {
  param([string]$Path, [string]$JsonText)
  [System.IO.File]::WriteAllText($Path, $JsonText.TrimEnd() + "`n", $utf8NoBom)
}

function Read-MergedMcpPacks {
  $merged = [ordered]@{}
  foreach ($path in @($mcpPacksPath, $mcpLocalPath)) {
    if (-not (Test-Path -LiteralPath $path)) { continue }
    $raw = Get-Content -LiteralPath $path -Raw
    if (-not $raw.Trim()) { continue }
    $obj = $raw | ConvertFrom-Json
    foreach ($packProp in $obj.PSObject.Properties) {
      if (-not $merged.Contains($packProp.Name)) {
        $merged[$packProp.Name] = [ordered]@{}
      }
      foreach ($srvProp in $packProp.Value.PSObject.Properties) {
        $merged[$packProp.Name][$srvProp.Name] = $srvProp.Value
      }
    }
  }
  return $merged
}

function Read-McpConfigServers {
  $map = [ordered]@{}
  if (Test-Path -LiteralPath $mcpConfigPath) {
    $raw = Get-Content -LiteralPath $mcpConfigPath -Raw
    if ($raw.Trim()) {
      $obj = $raw | ConvertFrom-Json
      if ($null -ne $obj.mcpServers) {
        foreach ($prop in $obj.mcpServers.PSObject.Properties) {
          $map[$prop.Name] = $prop.Value
        }
      }
    }
  }
  return $map
}

function Write-McpConfigServers {
  param([System.Collections.IDictionary]$Servers)
  if ($Servers.Count -eq 0) {
    Write-JsonNoBom -Path $mcpConfigPath -JsonText "{`n  `"mcpServers`": {}`n}"
    return
  }
  $wrapper = [ordered]@{ mcpServers = $Servers }
  $json = $wrapper | ConvertTo-Json -Depth 10
  Write-JsonNoBom -Path $mcpConfigPath -JsonText $json
}

function Enable-McpPacks {
  param([string[]]$PackNames)
  $packs = Read-MergedMcpPacks
  $servers = Read-McpConfigServers
  $added = @()
  $missing = @()
  foreach ($packName in $PackNames) {
    if (-not $packs.Contains($packName)) {
      $missing += $packName
      continue
    }
    foreach ($srvKey in $packs[$packName].Keys) {
      $servers[$srvKey] = $packs[$packName][$srvKey]
      $added += $srvKey
    }
  }
  if ($added.Count -gt 0) {
    Write-McpConfigServers -Servers $servers
  }
  return @{ Added = $added; Missing = $missing }
}

function Set-PluginState {
  param([string]$Action, [string[]]$Names)
  foreach ($name in $Names) {
    & agy plugin $Action $name
    if ($LASTEXITCODE -ne 0) {
      throw "agy plugin $Action $name failed (exit $LASTEXITCODE)"
    }
  }
}

switch ($Command) {
  'status' {
    & agy plugin list
    if ($LASTEXITCODE -ne 0) { throw "agy plugin list failed (exit $LASTEXITCODE)" }

    $globalSkills = if (Test-Path -LiteralPath $globalSkillsDir) { @(Get-ChildItem -LiteralPath $globalSkillsDir -Directory | Select-Object -ExpandProperty Name | Sort-Object) } else { @() }
    $agentsSkills = if (Test-Path -LiteralPath $agentsSkillsDir) { @(Get-ChildItem -LiteralPath $agentsSkillsDir -Directory | Select-Object -ExpandProperty Name | Sort-Object) } else { @() }
    $packs = if (Test-Path -LiteralPath $packsDir) { @(Get-ChildItem -LiteralPath $packsDir -Directory | Select-Object -ExpandProperty Name | Sort-Object) } else { @() }

    $mcpServers = Read-McpConfigServers
    $mcpNames = @($mcpServers.Keys | Sort-Object)
    $mcpPacks = Read-MergedMcpPacks
    $mcpPackNames = @($mcpPacks.Keys | Sort-Object)

    Write-Host "GLOBAL_SKILLS=$($globalSkills.Count) ($($globalSkills -join ', '))"
    Write-Host "AGENTS_SKILLS=$($agentsSkills.Count)"
    Write-Host "SKILL_PACKS=$($packs.Count) ($($packs -join ', '))"
    Write-Host "MCP_SERVERS=$($mcpNames.Count) ($($mcpNames -join ', '))"
    Write-Host "MCP_PACKS=$($mcpPackNames -join ', ')"
  }

  'minimal' {
    Set-PluginState -Action 'disable' -Names $domainPlugins
    Write-McpConfigServers -Servers ([ordered]@{})
    Write-Host 'Switched to minimal stack (workflow-guardrails remains enabled; mcp_config.json reset to empty). Restart Antigravity to disconnect running MCP servers.'
  }

  { $_ -in @('3d', 'games') } {
    $res = Enable-McpPacks -PackNames @($Command)
    if ($res.Added.Count -eq 0) {
      Write-Host "MCP pack '$Command' is not defined in mcp_packs.json or mcp_packs.local.json (no changes made)."
    } else {
      Write-Host "Enabled '$Command' MCP pack: $($res.Added -join ', '). Restart Antigravity (or refresh MCP Servers) to connect."
    }
  }

  { $_ -in @('web', 'bio', 'ai', 'docs') } {
    Set-PluginState -Action 'enable' -Names $stacks[$Command]
    Write-Host "Enabled '$Command' stack: $($stacks[$Command] -join ', '). Reload or start a new conversation to activate."
  }

  'all' {
    Set-PluginState -Action 'enable' -Names $stacks['all']
    $allPacks = Read-MergedMcpPacks
    $allPackNames = @($allPacks.Keys)
    $added = @()
    if ($allPackNames.Count -gt 0) {
      $res = Enable-McpPacks -PackNames $allPackNames
      $added = $res.Added
    }
    Write-Host "Enabled all domain plugins and MCP packs ($($added -join ', ')). Restart Antigravity to activate."
  }

  'attach-skills' {
    if (-not $RepoPath -or -not $Preset) {
      throw 'Usage: stack.ps1 attach-skills <repoPath> <web|streamlit>'
    }
    $resolvedRepo = (Resolve-Path -LiteralPath $RepoPath).Path
    $nojekyll = Join-Path $resolvedRepo '.nojekyll'
    $gitignore = Join-Path $resolvedRepo '.gitignore'

    if (Test-Path -LiteralPath $nojekyll) {
      $ignored = $false
      if (Test-Path -LiteralPath $gitignore) {
        $lines = Get-Content -LiteralPath $gitignore
        foreach ($line in $lines) {
          $trim = $line.Trim()
          if ($trim -in @('.agents', '.agents/', '/.agents', '/.agents/')) {
            $ignored = $true
            break
          }
        }
      }
      if (-not $ignored) {
        throw "Refusing to create .agents/skills.json in GitHub Pages root repo ($resolvedRepo): add '.agents/' to .gitignore first so internal config is not published."
      }
    }

    $agentsDir = Join-Path $resolvedRepo '.agents'
    New-Item -ItemType Directory -Path $agentsDir -Force | Out-Null
    $skillsJsonPath = Join-Path $agentsDir 'skills.json'

    $payload = [ordered]@{
      entries = @(
        [ordered]@{
          path = '~/.gemini/config/skill-packs'
          include_only = $skillPresets[$Preset]
        }
      )
    }
    Write-JsonNoBom -Path $skillsJsonPath -JsonText ($payload | ConvertTo-Json -Depth 4)
    Write-Host "Wrote $skillsJsonPath with preset '$Preset' ($($skillPresets[$Preset].Count) skills)."
  }
}
