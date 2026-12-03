# Установка OMNEX на Windows 10/11.
# Ставит недостающее (Python 3.13, Node.js LTS, Git) через winget, готовит окружение Python
# и запускает мастер, который задаёт вопросы и настраивает всё остальное.
# Запуск: двойной щелчок по install.cmd (или: powershell -ExecutionPolicy Bypass -File install.ps1)
# Continue: в PowerShell 5.1 при Stop любой вывод программы в stderr обрывает скрипт; коды выхода проверяем сами.
$ErrorActionPreference = 'Continue'
Set-Location $PSScriptRoot
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$env:PYTHONUTF8 = '1'

function Say($text) { Write-Host ''; Write-Host $text -ForegroundColor Cyan }
function Note($text) { Write-Host "  $text" }
function Fail($text) { Write-Host ''; Write-Host "Ошибка: $text" -ForegroundColor Red; exit 1 }

function Refresh-Path {
    $machine = [Environment]::GetEnvironmentVariable('Path', 'Machine')
    $user = [Environment]::GetEnvironmentVariable('Path', 'User')
    $env:Path = "$machine;$user"
}

function Find-Python {
    $candidates = @()
    if (Get-Command py -ErrorAction SilentlyContinue) {
        foreach ($v in '3.13', '3.12') {
            $p = (& py "-$v" -c 'import sys; print(sys.executable)' 2>$null)
            if ($LASTEXITCODE -eq 0 -and $p) { $candidates += $p.Trim() }
        }
    }
    $candidates += "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe", "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe"
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*WindowsApps*') { $candidates += $cmd.Source }
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) {
            & $c -c 'import sys; sys.exit(sys.version_info < (3, 12))' 2>$null
            if ($LASTEXITCODE -eq 0) { return $c }
        }
    }
    return $null
}

function Node-Ok {
    if (-not (Get-Command node -ErrorAction SilentlyContinue)) { return $false }
    # Только «node --version»: PowerShell 5.1 срезает двойные кавычки в аргументах программ,
    # и выражение вида split(".") дошло бы до node сломанным — проверка ошибочно считала бы Node.js отсутствующим.
    $version = "$(& node --version 2>$null)"
    if ($version -notmatch '^v(\d+)\.') { return $false }
    return [int]$Matches[1] -ge 20
}

function Winget-Install($id, $name, $scope) {
    Say $name
    $wingetArgs = @('install', '-e', '--id', $id, '--accept-source-agreements', '--accept-package-agreements')
    if ($scope) { $wingetArgs += @('--scope', $scope) }
    & winget @wingetArgs
    Refresh-Path
}

Say 'Установка OMNEX'
$python = Find-Python
$missing = @()
if (-not $python) { $missing += 'Python 3.12+' }
if (-not (Node-Ok)) { $missing += 'Node.js 20+' }
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { $missing += 'Git (нужен и для Claude Code)' }
if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) { Note 'Внимание: нет клиента OpenSSH — он нужен только для публикации через свой VPS.' }

if ($missing.Count -gt 0) {
    Note ('Не хватает: ' + ($missing -join ', '))
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        Fail 'Нет winget. Установите «Установщик приложений» (App Installer) из Microsoft Store или поставьте программы вручную: python.org, nodejs.org, git-scm.com'
    }
    Note 'Windows может попросить подтверждение администратора для Node.js и Git.'
    $answer = Read-Host '  ? Установить? [Д/н]'
    if ($answer -match '^(н|нет|n|no)$') { Fail 'Без них OMNEX не заработает' }
    if (-not $python) { Winget-Install 'Python.Python.3.13' 'Python 3.13' 'user'; $python = Find-Python }
    if (-not (Node-Ok)) { Winget-Install 'OpenJS.NodeJS.LTS' 'Node.js LTS' $null }
    if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Winget-Install 'Git.Git' 'Git' $null }
}

if (-not $python) { Fail 'Python 3.12+ не установился' }
if (-not (Node-Ok)) { Fail 'Node.js 20+ не установился. Закройте окно, откройте install.cmd ещё раз' }
Note ("Python: " + (& $python --version) + "   Node.js: " + (& node --version))

Say 'Окружение Python'
Set-Location "$PSScriptRoot\backend"
if (-not (Test-Path '.venv\Scripts\python.exe')) {
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Fail 'Не удалось создать окружение Python' }
}
& .venv\Scripts\python.exe -m pip install --quiet --upgrade pip
& .venv\Scripts\python.exe -m pip install --quiet -r requirements.txt
if ($LASTEXITCODE -ne 0) { Fail 'Не удалось установить зависимости Python' }
Note 'Готово'

& .venv\Scripts\python.exe -m app.wizard @args
exit $LASTEXITCODE
