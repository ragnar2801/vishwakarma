$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$buildRoot = Join-Path $project '.build-tools\rasterizer-sm75'
$sourceRoot = Join-Path $project 'ComfyUI\custom_nodes\ComfyUI-Hunyuan3DWrapper\hy3dgen\texgen\custom_rasterizer'
New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null
Copy-Item -LiteralPath (Join-Path $sourceRoot 'setup.py') -Destination $buildRoot -Force
Copy-Item -LiteralPath (Join-Path $sourceRoot 'custom_rasterizer') -Destination $buildRoot -Recurse -Force
Copy-Item -LiteralPath (Join-Path $sourceRoot 'lib') -Destination $buildRoot -Recurse -Force
$header = Join-Path $buildRoot 'lib\custom_rasterizer_kernel\rasterizer.h'
$headerText = [IO.File]::ReadAllText($header).Replace('#include <ATen/cuda/CUDAContext.h>','#include <c10/cuda/CUDAStream.h>')
[IO.File]::WriteAllText($header,$headerText)
$kernel = Join-Path $buildRoot 'lib\custom_rasterizer_kernel\rasterizer_gpu.cu'
$kernelText = [IO.File]::ReadAllText($kernel).Replace('at::cuda::getCurrentCUDAStream()','c10::cuda::getCurrentCUDAStream()').Replace('barycentricFromImgcoordGPU<<<(width * height + 255)/256, 256>>>','barycentricFromImgcoordGPU<<<(width * height + 255)/256, 256, 0, c10::cuda::getCurrentCUDAStream()>>>')
[IO.File]::WriteAllText($kernel,$kernelText)
$setup = Join-Path $buildRoot 'setup.py'
[IO.File]::WriteAllText($setup,([IO.File]::ReadAllText($setup).Replace('version = f"0.1.0+torch{torch_version}.{cuda_version}"','version = f"0.1.0+torch{torch_version}.{cuda_version}.sm75"')))
$vsWhere = 'C:\Program Files (x86)\Microsoft Visual Studio\Installer\vswhere.exe'
$vsRoot = & $vsWhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vsRoot) { throw 'Visual Studio C++ build tools were not found.' }
$devCmd = Join-Path $vsRoot 'Common7\Tools\VsDevCmd.bat'
$command = '"' + $devCmd + '" -no_logo -arch=x64 -host_arch=x64 >nul && set'
& $env:ComSpec /d /s /c $command | ForEach-Object {
    if ($_ -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($matches[1],$matches[2],'Process') }
}
$env:CUDA_HOME = Join-Path $project '.build-tools\cuda-12.8'
$env:CUDA_PATH = $env:CUDA_HOME
$env:PATH = (Join-Path $env:CUDA_HOME 'bin') + ';' + $env:PATH
$env:TORCH_CUDA_ARCH_LIST = '7.5'
$env:MAX_JOBS = '1'
$env:DISTUTILS_USE_SDK = '1'
$env:UV_CACHE_DIR = Join-Path $project '.uv-cache'
Set-Location -LiteralPath $buildRoot
& (Join-Path $project '.venv\Scripts\python.exe') setup.py bdist_wheel
if ($LASTEXITCODE -ne 0) { throw 'Rasterizer compilation failed.' }
$wheel = Get-ChildItem -LiteralPath (Join-Path $buildRoot 'dist') -Filter '*sm75*.whl' | Select-Object -First 1
$destination = Join-Path $project 'ComfyUI\custom_nodes\ComfyUI-Hunyuan3DWrapper\wheels'
Copy-Item -LiteralPath $wheel.FullName -Destination $destination -Force
& uv pip install --python (Join-Path $project '.venv\Scripts\python.exe') --no-deps --reinstall-package custom-rasterizer (Join-Path $destination $wheel.Name)
if ($LASTEXITCODE -ne 0) { throw 'Rasterizer installation failed.' }
