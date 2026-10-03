$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "..")).Path
$venvDirectory = Join-Path $projectRoot ".venv"
$venvPython = Join-Path $venvDirectory "Scripts\python.exe"
$envFile = Join-Path $projectRoot ".env"

function Find-Python {
    $codexPython = Join-Path $env:USERPROFILE ".cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
    if (Test-Path -LiteralPath $codexPython) {
        return $codexPython
    }

    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $pythonCommand) {
        return $pythonCommand.Source
    }

    throw "找不到 Python。請先安裝 Python 3.11 以上版本：https://www.python.org/downloads/"
}

try {
    if (-not (Test-Path -LiteralPath $venvPython)) {
        Write-Host "第一次啟動：正在建立免費的執行環境……" -ForegroundColor Cyan
        $basePython = Find-Python
        & $basePython -m venv $venvDirectory
        if ($LASTEXITCODE -ne 0) { throw "建立 Python 環境失敗。" }

        & $venvPython -m pip install --disable-pip-version-check -e $projectRoot
        if ($LASTEXITCODE -ne 0) { throw "安裝 Bot 套件失敗。請確認網路連線。" }
    }

    if (-not (Test-Path -LiteralPath $envFile)) {
        Write-Host "請貼上 Discord Developer Portal 顯示的 Bot Token。" -ForegroundColor Yellow
        Write-Host "輸入時畫面不會顯示字元，這是正常的。Token 不會離開這台電腦。"
        $secureToken = Read-Host "Bot Token" -AsSecureString
        $tokenPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureToken)
        try {
            $plainToken = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($tokenPointer)
            if ([string]::IsNullOrWhiteSpace($plainToken)) { throw "Token 不可為空白。" }
            [IO.File]::WriteAllText($envFile, "DISCORD_TOKEN=$plainToken`r`n", [Text.UTF8Encoding]::new($false))
        }
        finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($tokenPointer)
            $plainToken = $null
        }
        Write-Host "Token 已安全儲存在本機 .env（此檔案已被 Git 忽略）。" -ForegroundColor Green
    }

    Set-Location -LiteralPath $projectRoot
    Write-Host "正在啟動 Oreno Tong……請保持這個視窗開啟。" -ForegroundColor Green
    & $venvPython -m card_party_bot
}
catch {
    Write-Host "啟動失敗：$($_.Exception.Message)" -ForegroundColor Red
    exit 1
}

