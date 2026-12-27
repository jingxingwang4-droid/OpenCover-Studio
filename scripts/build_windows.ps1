param(
    [ValidateSet('Modern','Legacy')][string]$Profile = 'Modern',
    [switch]$PrivateBase
)
$ErrorActionPreference = 'Stop'
$name = "OpenCoverStudio-NVIDIA-$Profile"
$python = '.venv\Scripts\python.exe'
$iconSource = 'assets\图标.jpg'
$icon = 'build\图标.ico'

if (-not (Test-Path -LiteralPath $iconSource)) {
    throw "缺少图标源文件：$iconSource"
}
New-Item -ItemType Directory -Path 'build' -Force | Out-Null
& $python -c "from PIL import Image; image=Image.open(r'$iconSource').convert('RGBA'); image.save(r'$icon', format='ICO', sizes=[(16,16),(24,24),(32,32),(48,48),(64,64),(128,128),(256,256)])"
if ($LASTEXITCODE -ne 0) { throw '图标转换失败' }

$guiArgs = @(
    '-m', 'PyInstaller', '--noconfirm', '--clean', '--windowed', '--onedir',
    '--name', $name, '--icon', $icon, '--paths', 'src',
    '--add-data', 'assets;assets', '--add-data', 'config;config'
)
$workerArgs = @(
    '-m', 'PyInstaller', '--noconfirm', '--clean', '--console', '--onefile',
    '--name', 'OpenCoverStudioWorker', '--paths', 'src'
)
$trainingRuntime = 'src/opencover/workers/rvc_training_runtime.py;workers'
$guiArgs += @('--add-data', $trainingRuntime)
$workerArgs += @('--add-data', $trainingRuntime)

if ($PrivateBase) {
    $excludedModules = @(
        'opencover.lyrics',
        'opencover.pipelines.lyric_cover',
        'opencover.workers.lyric_cover_worker',
        'opencover.pipelines.lyric_recognition',
        'opencover.workers.lyric_recognition_worker'
    )
    foreach ($module in $excludedModules) {
        $guiArgs += @('--exclude-module', $module)
        $workerArgs += @('--exclude-module', $module)
    }
} else {
    $lyricRuntimeFiles = @(
        'yue2_runtime.py',
        'alignment_runtime.py',
        'rvc_batch_runtime.py',
        'vocalparse_runtime.py'
    )
    foreach ($runtimeFile in $lyricRuntimeFiles) {
        $data = "src/opencover/workers/$runtimeFile;workers"
        $guiArgs += @('--add-data', $data)
        $workerArgs += @('--add-data', $data)
    }
}

$guiArgs += 'app.py'
& $python @guiArgs
if ($LASTEXITCODE -ne 0) { throw 'GUI 打包失败' }
$release = Join-Path 'dist' $name

$workerArgs += 'worker_entry.py'
& $python @workerArgs
if ($LASTEXITCODE -ne 0) { throw 'Worker 打包失败' }
Copy-Item -LiteralPath 'dist\OpenCoverStudioWorker.exe' -Destination $release -Force

# Local test songs and the derived Jingque preview source are valid local QA
# inputs, but their redistribution rights are not established.
$localOnlyAssets = @(
    (Join-Path $release '_internal\assets\audio'),
    (Join-Path $release '_internal\assets\test_source'),
    (Join-Path $release '_internal\assets\preview_sources\jingque_first_line.wav')
)
foreach ($localOnlyAsset in $localOnlyAssets) {
    if (Test-Path -LiteralPath $localOnlyAsset) {
        Remove-Item -LiteralPath $localOnlyAsset -Recurse -Force
    }
}
Copy-Item -LiteralPath 'README.md','LICENSE','THIRD_PARTY_NOTICES.md','RESOURCE_SOURCES.md' -Destination $release
Copy-Item -LiteralPath 'config' -Destination $release -Recurse -Force
$releaseAssets = Join-Path $release 'assets'
New-Item -ItemType Directory -Path $releaseAssets -Force | Out-Null
Get-ChildItem -LiteralPath 'assets' -Force | Where-Object { $_.Name -notin @('audio', 'test_source') } | ForEach-Object {
    Copy-Item -LiteralPath $_.FullName -Destination $releaseAssets -Recurse -Force
}
$releaseJingquePreview = Join-Path $releaseAssets 'preview_sources\jingque_first_line.wav'
if (Test-Path -LiteralPath $releaseJingquePreview) {
    Remove-Item -LiteralPath $releaseJingquePreview -Force
}
if (Test-Path -LiteralPath 'ffmpeg') { Copy-Item -LiteralPath 'ffmpeg' -Destination (Join-Path $release 'ffmpeg') -Recurse }
New-Item -ItemType Directory -Path (Join-Path $release 'external_backends') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $release 'weights\rvc\bundled') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $release 'weights\rvc\user_models') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $release 'weights\ddsp\bundled') -Force | Out-Null
New-Item -ItemType Directory -Path (Join-Path $release 'weights\ddsp\user_models') -Force | Out-Null

Write-Host "Built dist/$name/$name.exe and hidden-launch worker protocol executable."
