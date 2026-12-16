$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$keeperDir = Join-Path $root 'keeper'
$keeperExe = Join-Path $keeperDir 'keeper.exe'
$python = Join-Path $root 'runtime\python\checkin-scheduler.exe'
if (-not (Test-Path -LiteralPath $python)) {
  $python = Join-Path $root 'runtime\python\python.exe'
}
$pythonName = Split-Path -Leaf $python
$scheduler = Join-Path $root 'bridge\scheduler.py'

foreach ($p in @($keeperExe, $python, $scheduler)) {
  if (-not (Test-Path -LiteralPath $p)) {
    Write-Host "[setup] Missing required file: $p"
    exit 1
  }
}

$iniPath = Join-Path $keeperDir 'keeper.ini'
$lines = @(
  '[process1]',
  'name=checkin scheduler',
  "exe=$pythonName",
  "path=$python",
  "args=`"$scheduler`"",
  'hidden=1',
  'menu=checkin scheduler'
)
$iniText = ($lines -join "`r`n") + "`r`n"

# keeper reads keeper.ini through GetPrivateProfileStringW (ANSI INI). Write with the
# system ANSI code page; fall back to UTF-16 LE with BOM if the path is not representable.
try {
  $acp = [System.Globalization.CultureInfo]::CurrentCulture.TextInfo.ANSICodePage
  $enc = [System.Text.Encoding]::GetEncoding($acp)
  $bytes = $enc.GetBytes($iniText)
  if ($enc.GetString($bytes) -eq $iniText) {
    [System.IO.File]::WriteAllBytes($iniPath, $bytes)
  } else {
    [System.IO.File]::WriteAllText($iniPath, $iniText, [System.Text.Encoding]::Unicode)
  }
} catch {
  [System.IO.File]::WriteAllText($iniPath, $iniText, [System.Text.Encoding]::Unicode)
}
Write-Host "[setup] Wrote keeper config: $iniPath"

# Add a startup shortcut so keeper starts at logon.
$startup = [Environment]::GetFolderPath('Startup')
$lnkPath = Join-Path $startup 'UESTC-AutoCheckin-Keeper.lnk'
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnkPath)
$shortcut.TargetPath = $keeperExe
$shortcut.WorkingDirectory = $keeperDir
$shortcut.WindowStyle = 7
$shortcut.Description = 'UESTC Auto Checkin Keeper'
$shortcut.Save()
Write-Host "[setup] Startup shortcut: $lnkPath"

# Start keeper unless another keeper process is already running.
$existing = Get-Process -Name 'keeper' -ErrorAction SilentlyContinue
if ($existing) {
  Write-Host "[setup] keeper is already running. New config written; restart that keeper to apply."
} else {
  Start-Process -FilePath $keeperExe -WorkingDirectory $keeperDir
  Write-Host "[setup] keeper started. Auto check-in is scheduled daily at 21:10."
}
Write-Host "[setup] Done. Logs: $(Join-Path $root 'logs')"
