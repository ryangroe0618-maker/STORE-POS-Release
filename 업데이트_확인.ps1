param(
    [string]$Repo = "ryangroe0618-maker/STORE-POS-Release",
    [string]$AssetName = ""
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VersionFile = Join-Path $Root ".grow_erp_version"
$ManifestFile = Join-Path $Root ".grow_erp_manifest.json"
$LogFile = Join-Path $Root "update_debug.log"
$ExePath = Join-Path $Root "GROW_ERP.exe"
$TempRoot = Join-Path $env:TEMP ("grow_erp_update_" + [guid]::NewGuid().ToString("N"))
$ZipPath = Join-Path $TempRoot "GROW_ERP_Update.zip"
$ManifestPath = Join-Path $TempRoot "update_manifest.json"
$ExtractPath = Join-Path $TempRoot "extract"

function Read-LocalVersion {
    if (Test-Path $VersionFile) {
        return (Get-Content $VersionFile -Raw).Trim()
    }
    return ""
}

function Write-Log([string]$Message) {
    $Line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
    Write-Host $Message
    Add-Content -Path $LogFile -Value $Line -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Find-AssetLike($Release, [string]$Pattern) {
    return $Release.assets |
        Where-Object { $_.name -like $Pattern } |
        Sort-Object -Property updated_at -Descending |
        Select-Object -First 1
}

function Get-ManifestChangedFiles($Manifest) {
    if (-not $Manifest -or -not $Manifest.changed_files) {
        return @()
    }
    return @($Manifest.changed_files | ForEach-Object {
        ([string]$_).Trim().Trim('"').Replace('\"', '').Replace('\', '/')
    })
}

function Test-SmallUpdateManifest($Manifest) {
    $ChangedFiles = Get-ManifestChangedFiles $Manifest
    if ($ChangedFiles.Count -eq 0) {
        return $false
    }
    foreach ($Path in $ChangedFiles) {
        if ($Path -notin @("업데이트_확인.ps1", "START_WINDOWS.cmd", "GROW_ERP_강제업데이트.cmd", "GitHub_업데이트.bat", "GROW_ERP_시작.vbs", ".github/workflows/build-windows-exe.yml")) {
            return $false
        }
    }
    return $true
}

function Find-AssetByNameOrPattern($Release, [string]$Name, [string[]]$Patterns) {
    if ($Name) {
        $Asset = $Release.assets | Where-Object { $_.name -eq $Name } | Select-Object -First 1
        if ($Asset) {
            return $Asset
        }
    }
    foreach ($Pattern in $Patterns) {
        $Asset = Find-AssetLike $Release $Pattern
        if ($Asset) {
            return $Asset
        }
    }
    return $null
}

function Resolve-PackageRoot([string]$Path) {
    $Candidates = @()
    $Candidates += Get-Item -Path $Path
    $Candidates += Get-ChildItem -Path $Path -Directory -Recurse -Force -ErrorAction SilentlyContinue

    $Best = $null
    $BestScore = -1
    foreach ($Candidate in $Candidates) {
        $Score = 0
        if (Test-Path (Join-Path $Candidate.FullName "GROW_ERP.exe")) { $Score += 3 }
        if (Test-Path (Join-Path $Candidate.FullName "실행.py")) { $Score += 2 }
        if (Test-Path (Join-Path $Candidate.FullName "shipping_scan")) { $Score += 2 }
        if (Test-Path (Join-Path $Candidate.FullName "스퀘어원 행사 pos")) { $Score += 2 }
        if (Test-Path (Join-Path $Candidate.FullName "업데이트_확인.ps1")) { $Score += 1 }
        if ($Score -gt $BestScore) {
            $Best = $Candidate.FullName
            $BestScore = $Score
        }
    }

    if ($Best -and $BestScore -gt 0) {
        return $Best
    }
    return $Path
}

function Stop-RunningGrowErp {
    $Processes = @(Get-Process -Name "GROW_ERP" -ErrorAction SilentlyContinue)
    if ($Processes.Count -eq 0) {
        return
    }

    Write-Log "[GROW ERP] 실행 중인 GROW_ERP.exe를 종료하고 업데이트합니다."
    $Processes | Stop-Process -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
}

function Copy-PackageContents([string]$SourcePath, [string]$DestinationPath) {
    Stop-RunningGrowErp

    $Robocopy = Get-Command robocopy.exe -ErrorAction SilentlyContinue
    if ($Robocopy) {
        & robocopy.exe $SourcePath $DestinationPath /E /R:3 /W:2 /XD ".git" ".github" ".venv" "build" "dist" "__pycache__" "배포" /XF ".grow_erp_version" ".grow_erp_manifest.json" | Out-Null
        if ($LASTEXITCODE -gt 7) {
            throw "robocopy 복사 실패: exit code $LASTEXITCODE"
        }
        return
    }

    Get-ChildItem -Path $SourcePath -Force | ForEach-Object {
        if ($_.Name -notin @(".git", ".github", ".venv", "build", "dist", "__pycache__", "배포", ".grow_erp_version", ".grow_erp_manifest.json")) {
            Copy-Item -Path $_.FullName -Destination $DestinationPath -Recurse -Force
        }
    }
}

function Assert-UpdateApplied([string]$DestinationPath) {
    if ((Test-Path (Join-Path $DestinationPath "GROW_ERP.exe")) -or (Test-Path (Join-Path $DestinationPath "실행.py"))) {
        return
    }
    throw "업데이트 검증 실패: GROW_ERP.exe 또는 실행.py를 찾을 수 없습니다."
}

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $Headers = @{
        "User-Agent" = "GROW-ERP-Updater"
        "Accept" = "application/vnd.github+json"
    }
    $Release = Invoke-RestMethod -Uri "https://api.github.com/repos/$Repo/releases/latest" -Headers $Headers -TimeoutSec 20

    $RemoteVersion = [string]$Release.tag_name
    $LocalVersion = Read-LocalVersion
    Write-Log "[GROW ERP] 설치 폴더: $Root"
    Write-Log "[GROW ERP] 현재 버전: $LocalVersion / 최신 버전: $RemoteVersion"
    $ManifestAsset = Find-AssetLike $Release "GROW_ERP_UpdateManifest*.json"
    $Manifest = $null

    New-Item -ItemType Directory -Force -Path $TempRoot, $ExtractPath | Out-Null

    if ($ManifestAsset) {
        Invoke-WebRequest -Uri $ManifestAsset.browser_download_url -OutFile $ManifestPath -Headers @{ "User-Agent" = "GROW-ERP-Updater" } -TimeoutSec 60
        $Manifest = Get-Content $ManifestPath -Raw | ConvertFrom-Json
        Write-Log "[GROW ERP] 업데이트 방식: $($Manifest.update_type)"
    }

    if ((Test-Path $ExePath) -and $LocalVersion -eq $RemoteVersion) {
        Write-Log "[GROW ERP] 이미 최신 버전입니다: $RemoteVersion"
        exit 0
    }

    $Asset = $null
    $UpdateType = "exe"
    if ($Manifest -and $Manifest.update_type) {
        $UpdateType = [string]$Manifest.update_type
    }
    if (Test-SmallUpdateManifest $Manifest) {
        $UpdateType = "script"
        Write-Log "[GROW ERP] 변경 파일 기준으로 작은 업데이트를 적용합니다."
    }

    if ($AssetName) {
        $Asset = $Release.assets | Where-Object { $_.name -eq $AssetName } | Select-Object -First 1
    }
    if (-not $Asset -and $UpdateType -eq "script") {
        $Asset = Find-AssetByNameOrPattern $Release ([string]$Manifest.script_zip) @("GROW_ERP_Update*.zip")
    }
    if (-not $Asset) {
        $Asset = Find-AssetByNameOrPattern $Release ([string]$Manifest.exe_zip) @("GROW_ERP_Windows_EXE*.zip", "GROW_ERP_Windows*.zip")
        $UpdateType = "exe"
    }

    if (-not $Asset) {
        Write-Log "[GROW ERP] 최신 릴리즈에 업데이트 ZIP 파일이 없습니다. 현재 버전으로 실행합니다."
        exit 0
    }

    Write-Log "[GROW ERP] 최신 패키지를 다운로드합니다: $RemoteVersion / $($Asset.name) / $UpdateType"
    Invoke-WebRequest -Uri $Asset.browser_download_url -OutFile $ZipPath -Headers @{ "User-Agent" = "GROW-ERP-Updater" } -TimeoutSec 600

    Write-Log "[GROW ERP] 최신 패키지를 적용합니다..."
    Expand-Archive -Path $ZipPath -DestinationPath $ExtractPath -Force

    $SourcePath = Resolve-PackageRoot $ExtractPath
    Write-Log "[GROW ERP] 패키지 적용 원본: $SourcePath"
    Copy-PackageContents $SourcePath $Root
    Assert-UpdateApplied $Root

    Set-Content -Path $VersionFile -Value $RemoteVersion -Encoding UTF8
    if ($Manifest) {
        Copy-Item -Path $ManifestPath -Destination $ManifestFile -Force
    }
    Write-Log "[GROW ERP] 업데이트 완료: $RemoteVersion"
    exit 0
} catch {
    Write-Log "[GROW ERP] 자동 EXE 업데이트 확인 실패: $($_.Exception.Message)"
    Write-Log "[GROW ERP] 현재 설치된 버전으로 계속 실행합니다."
    exit 1
} finally {
    if (Test-Path $TempRoot) {
        Remove-Item -Path $TempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
