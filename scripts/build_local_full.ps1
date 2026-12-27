param([ValidateSet('Modern')][string]$Profile = 'Modern')
$ErrorActionPreference = 'Stop'

$version = 'v0.1测试版'
$name = "OpenCoverStudio-NVIDIA-$Profile"
$base = Join-Path 'dist' $name
$target = Join-Path 'release_private' "OCS-Private-Modern-$version"
if (Test-Path -LiteralPath $target) {
    throw "目标已存在，不会覆盖：$target"
}

& "$PSScriptRoot\build_windows.ps1" -Profile $Profile -PrivateBase
New-Item -ItemType Directory -Path $target -Force | Out-Null

function Copy-Tree([string]$Source, [string]$Destination) {
    if (-not (Test-Path -LiteralPath $Source)) { throw "缺少目录：$Source" }
    New-Item -ItemType Directory -Path $Destination -Force | Out-Null
    & robocopy.exe $Source $Destination /E /COPY:DAT /DCOPY:T /R:2 /W:2 /NFL /NDL /NJH /NJS /NP /XD .git __pycache__ .pytest_cache .cache /XF *.pyc *.pyo
    if ($LASTEXITCODE -ge 8) { throw "复制失败（robocopy $LASTEXITCODE）：$Source" }
}

Copy-Tree $base $target
foreach ($backend in @('msst', 'uvr5', 'rvc', 'ddsp')) {
    Copy-Tree (Join-Path 'external_backends' $backend) (Join-Path $target "external_backends\$backend")
}
Copy-Tree 'weights\rvc' (Join-Path $target 'weights\rvc')
Copy-Tree 'weights\ddsp' (Join-Path $target 'weights\ddsp')

# RVC's source checkout contains development-machine absolute paths. The CLI
# resolves these relative values from external_backends\rvc on every computer.
$portableRvcEnv = @'
weight_root=models
weight_uvr5_root=
index_root=models
rmvpe_root=models
hubert_path=models/hubert_base.pt
save_uvr_path=../../workspace/outputs
TEMP=../../workspace/temp/rvc
pretrained=
'@
Set-Content -LiteralPath (Join-Path $target 'external_backends\rvc\.env') -Value $portableRvcEnv -Encoding UTF8

# The first downloaded Sakiko DDSP community model is intentionally absent from
# this private test package. Keep the later local training and unrelated voices.
$earliestSakiko = Join-Path $target 'weights\ddsp\bundled\toyokawa_sakiko_ddsp'
if (Test-Path -LiteralPath $earliestSakiko) {
    Remove-Item -LiteralPath $earliestSakiko -Recurse -Force
}

Set-Content -LiteralPath (Join-Path $target 'PRIVATE_EDITION') -Value $version -Encoding UTF8
Copy-Item -LiteralPath 'docs\LOCAL_ONLY_FULL_PACKAGE.txt' -Destination $target

foreach ($backend in @('msst', 'uvr5', 'rvc', 'ddsp')) {
    $portableScript = Join-Path $PSScriptRoot 'make_backend_runtime_portable.ps1'
    $backendTarget = Join-Path $target "external_backends\$backend"
    if ($backend -eq 'rvc') {
        & $portableScript -BackendRoot $backendTarget -RvcEditablePackages
    } else {
        & $portableScript -BackendRoot $backendTarget
    }
}
Get-ChildItem -LiteralPath (Join-Path $target 'external_backends') -Recurse -Filter 'pyvenv.cfg' -File -ErrorAction SilentlyContinue | Remove-Item -Force

$portableNotice = @'
OpenCover Studio 私人跨电脑包 v0.1测试版
=========================================

仅供包的所有者在自己的 Windows 电脑之间复制使用，不得公开上传、出售或转发。
建议解压到短路径，例如 C:\OCS；不要直接在压缩包内运行。
目标电脑需要 64 位 Windows 10/11、NVIDIA 显卡和与包内 CUDA 13.0 运行时兼容的 NVIDIA 驱动；无需安装 Python、Conda 或 CUDA Toolkit。
改词翻唱正在开发中，本测试版未打包 Vevo2、GAME、DiffSinger、Alignment、VISinger2 及相关运行文件。
最早下载的丰川祥子 DDSP 社区模型已移除；保留后来的本机训练版。
旧版 NVIDIA 显卡适配只完成代码路径与自动显存降级验证，尚未在实体旧显卡/CUDA 11.8 环境验收，本 Modern 包不应视为 Legacy 包。
'@
Set-Content -LiteralPath (Join-Path $target '请先阅读-私人包.txt') -Value $portableNotice -Encoding UTF8

$exe = Join-Path $target "$name.exe"
if (-not (Test-Path -LiteralPath $exe)) { throw "组装后缺少 EXE：$exe" }
$bytes = (Get-ChildItem -LiteralPath $target -Recurse -File | Measure-Object Length -Sum).Sum
Write-Host "Built local-only full package: $target ($([math]::Round($bytes / 1GB, 2)) GiB)"
