<#
.SYNOPSIS
    UltimateDESIGN (urban-planning-system) 一键开发环境搭建脚本（Windows PowerShell 5.1+）
.DESCRIPTION
    1. 自动定位 Python 3.13（优先 py -3.13，其次仓库 WinPython，其次 PATH 中的 python 3.13）
    2. 创建或重建 .venv 虚拟环境并安装 requirements.lock.txt
    3. 预装/校验 DuckDB spatial 扩展
    4. 从 *.example* 模板补齐 .env、config/project.yaml、config/student_info.json（绝不覆盖已有文件）
    5. 可选安装并构建前端 (desktop/frontend) 与 Electron 依赖
    6. 执行 tools/check_env.py 自检
#>
param(
    [switch]$Offline,
    [switch]$SkipFrontend,
    [switch]$ForceRebuildVenv
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  UltimateDESIGN 开发环境一键搭建 (Python 3.13)" -ForegroundColor Cyan
Write-Host "============================================================" -ForegroundColor Cyan

# 1. 定位 Python 3.13
$PyCmd = $null
$PyArgs = @()
$UsingWinPython = $false

$WinPy = Join-Path $RepoRoot "WinPython\python\python.exe"
try {
    $py313Path = & py -3.13 -c "import sys; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $py313Path -and (Test-Path $py313Path.Trim())) {
        $PyCmd = $py313Path.Trim()
    }
} catch {}

if (-not $PyCmd -and (Test-Path $WinPy)) {
    $PyCmd = $WinPy
    $UsingWinPython = $true
}

if (-not $PyCmd) {
    $sysPy = Get-Command python -ErrorAction SilentlyContinue
    if ($sysPy) {
        $ver = & $sysPy.Source -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
        if ($ver -and $ver.Trim() -eq "3.13") {
            $PyCmd = $sysPy.Source
        }
    }
}

if (-not $PyCmd) {
    Write-Host "[错误] 未找到 Python 3.13！" -ForegroundColor Red
    Write-Host "  - 如果你只需使用软件做课程设计/毕设，请直接下载 Releases 中的离线安装包 (.exe)，无需装 Python。" -ForegroundColor Yellow
    Write-Host "  - 如果你需要源码开发，请先安装 Python 3.13 (64-bit): https://www.python.org/downloads/release/python-31312/" -ForegroundColor Yellow
    exit 1
}

Write-Host "[1/6] 已定位 Python 3.13: $PyCmd" -ForegroundColor Green

# 2. 创建/校验 .venv
$VenvDir = Join-Path $RepoRoot ".venv"
$VenvPy = Join-Path $VenvDir "Scripts\python.exe"

$NeedVenv = $ForceRebuildVenv -or (-not (Test-Path $VenvPy))
if (-not $NeedVenv) {
    $env:PYTHONNOUSERSITE = "1"
    $venvVer = & $VenvPy -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
    $pipOk = $false
    & $VenvPy -m pip --version 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) { $pipOk = $true }
    if (($venvVer -ne "3.13") -or (-not $pipOk)) {
        Write-Host "[2/6] 检测到现有 .venv 版本不匹配或已损坏，正在重建..." -ForegroundColor Yellow
        $NeedVenv = $true
    }
}

if ($NeedVenv) {
    if (Test-Path $VenvDir) {
        Remove-Item $VenvDir -Recurse -Force
    }
    if ($UsingWinPython -and $Offline) {
        Write-Host "[2/6] 使用离线便携 WinPython 继承包创建 .venv..." -ForegroundColor Cyan
        & $PyCmd -m venv --system-site-packages $VenvDir
    } else {
        Write-Host "[2/6] 正在创建纯净 Python 3.13 虚拟环境 .venv..." -ForegroundColor Cyan
        & $PyCmd -m venv $VenvDir
    }
    if ($LASTEXITCODE -ne 0 -or (-not (Test-Path $VenvPy))) {
        Write-Host "[错误] 创建 .venv 失败。" -ForegroundColor Red
        exit 1
    }
}
Write-Host "[2/6] 虚拟环境就绪: $VenvPy" -ForegroundColor Green

# 3. 安装 Python 依赖
$env:PYTHONNOUSERSITE = "1"
if (-not $Offline) {
    Write-Host "[3/6] 正在安装 Python 依赖 (requirements.lock.txt)..." -ForegroundColor Cyan
    & $VenvPy -m pip install --upgrade pip
    if (Test-Path (Join-Path $RepoRoot "requirements.lock.txt")) {
        & $VenvPy -m pip install -r (Join-Path $RepoRoot "requirements.lock.txt")
    } else {
        & $VenvPy -m pip install -e ".[dev]"
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[错误] Python 依赖安装失败，请检查网络或尝试 -Offline 模式。" -ForegroundColor Red
        exit 1
    }
} else {
    Write-Host "[3/6] 离线模式：跳过 pip 联网安装。" -ForegroundColor Yellow
}

# 4. 校验/预装 DuckDB spatial 扩展
Write-Host "[4/6] 正在校验 DuckDB Spatial 空间扩展..." -ForegroundColor Cyan
& $VenvPy -c "
import duckdb
from src.core.spatial_engine_v2 import SpatialEngineV2
conn = duckdb.connect(':memory:')
eng = SpatialEngineV2.__new__(SpatialEngineV2)
eng._load_spatial_extension(conn)
conn.execute('SELECT ST_Area(ST_GeomFromText(\'POLYGON((0 0, 1 0, 1 1, 0 1, 0 0))\'))').fetchone()
conn.close()
print('[OK] DuckDB spatial 扩展加载成功')
"
if ($LASTEXITCODE -ne 0) {
    Write-Host "[警告] DuckDB spatial 扩展暂未就绪。请联网运行一次，或将离线 spatial.duckdb_extension 放入 ~/.duckdb/extensions/。" -ForegroundColor Yellow
}

# 5. 从模板补齐本地配置（不覆盖已有文件）
Write-Host "[5/6] 正在检查本地配置模板..." -ForegroundColor Cyan
$TemplatePairs = @(
    @(".env.example", ".env"),
    @("config\project.example.yaml", "config\project.yaml"),
    @("config\student_info.example.json", "config\student_info.json")
)
foreach ($pair in $TemplatePairs) {
    $src = Join-Path $RepoRoot $pair[0]
    $dst = Join-Path $RepoRoot $pair[1]
    if ((Test-Path $src) -and (-not (Test-Path $dst))) {
        Copy-Item $src $dst
        Write-Host "  已从模板创建: $($pair[1])" -ForegroundColor Green
    }
}

# 6. 可选构建桌面前端
if (-not $SkipFrontend) {
    $FrontendDist = Join-Path $RepoRoot "desktop\frontend\dist\index.html"
    if (-not (Test-Path $FrontendDist)) {
        $Pnpm = Get-Command pnpm -ErrorAction SilentlyContinue
        $Npm = Get-Command npm -ErrorAction SilentlyContinue
        if ($Pnpm) {
            Write-Host "[6/6] 正在使用 pnpm 构建前端..." -ForegroundColor Cyan
            & $Pnpm.Source --dir (Join-Path $RepoRoot "desktop\frontend") install --frozen-lockfile
            & $Pnpm.Source --dir (Join-Path $RepoRoot "desktop\frontend") build
        } elseif ($Npm) {
            Write-Host "[6/6] 正在使用 npm 构建前端..." -ForegroundColor Cyan
            & $Npm.Source --prefix (Join-Path $RepoRoot "desktop\frontend") install
            & $Npm.Source --prefix (Join-Path $RepoRoot "desktop\frontend") run build
        } else {
            Write-Host "[6/6] 未检测到 Node.js/npm，跳过前端构建（可后续安装 Node.js 22+ 后补建）。" -ForegroundColor Yellow
        }
    } else {
        Write-Host "[6/6] 前端构建产物已存在，跳过重复构建。" -ForegroundColor Green
    }
} else {
    Write-Host "[6/6] 已指定 -SkipFrontend，跳过前端构建。" -ForegroundColor Yellow
}

# 最终诊断
Write-Host ""
& $VenvPy (Join-Path $RepoRoot "tools\check_env.py")
if ($LASTEXITCODE -ne 0) {
    Write-Host "[提示] 环境诊断存在告警，请查看上方输出。" -ForegroundColor Yellow
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "环境搭建完成！请运行根目录 start.bat 启动桌面工作站。" -ForegroundColor Green
