$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function CheckExit($label) { if ($LASTEXITCODE -ne 0) { throw "$label failed ($LASTEXITCODE)" } }
$version = '1.4.357.0'
$sdk = "C:\VulkanSDK\$version"
if (!(Test-Path "$sdk\Bin\glslc.exe")) {
    $installer = Join-Path $env:TEMP 'LocalAgent-VulkanSDK-1.4.357.0.exe'
    curl.exe --fail --location --retry 3 -o $installer "https://sdk.lunarg.com/sdk/download/$version/windows/vulkansdk-windows-X64-$version.exe"
    CheckExit 'SDK download'
    $p = Start-Process $installer -ArgumentList '--accept-licenses','--default-answer','--confirm-command','install' -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "SDK installation failed: $($p.ExitCode)" }
}
if (!(Test-Path "$sdk\Bin\glslc.exe")) { throw 'Vulkan SDK not found' }
$env:VULKAN_SDK=$sdk
$env:PATH="$sdk\Bin;C:\Program Files\LLVM\bin;C:\ProgramData\chocolatey\bin;$env:PATH"
if (!(Get-Command ninja -ErrorAction SilentlyContinue)) { choco install ninja --yes --no-progress; CheckExit 'Ninja installation' }
$clangVersion = ''
if (Get-Command clang++ -ErrorAction SilentlyContinue) { $clangVersion = (& clang++ --version | Out-String) }
if ($clangVersion -notmatch '22\.1\.8') { choco install llvm --version=22.1.8 --allow-downgrade --yes --no-progress; if ($LASTEXITCODE -notin @(0,1641,3010)) { throw 'LLVM installation failed' } }
if (!(Get-Command cmake -ErrorAction SilentlyContinue)) { throw 'CMake missing' }
# clang targeting MSVC must see the x64 SDK and C++ runtime libraries.
if (!$env:VCToolsInstallDir) {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (!(Test-Path $vswhere)) { throw 'Visual Studio C++ Build Tools (x64) missing' }
    $vs = (& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath | Select-Object -First 1)
    if (!$vs) { throw 'Visual Studio x64 C++ Build Tools missing' }
    $vcvars = Join-Path $vs 'VC\Auxiliary\Build\vcvars64.bat'
    $vars = cmd.exe /d /s /c "`"`"$vcvars`" >nul && set`""
    CheckExit 'Visual Studio x64 environment'
    foreach ($line in $vars) {
        if ($line -match '^([^=]+)=(.*)$') { [Environment]::SetEnvironmentVariable($Matches[1],$Matches[2],'Process') }
    }
}
$env:PATH="$sdk\Bin;C:\Program Files\LLVM\bin;$env:PATH"
# Use a unique build directory so an old DLL can never enter the packaged engine.
# Keep nested CMake ExternalProject paths below the MSVC MAX_PATH limit.
$driveRoot = [System.IO.Path]::GetPathRoot($PSScriptRoot)
$work = Join-Path $driveRoot ('la-' + [Guid]::NewGuid().ToString('N').Substring(0,8))
Write-Host "Short Vulkan build root: $work"
New-Item -ItemType Directory -Path $work | Out-Null
try {
    $archive = Join-Path $work "llama-patched.zip"
    python "$PSScriptRoot\assemble_engine_source.py" $archive
    CheckExit "Patched source SHA256"
    Expand-Archive -LiteralPath $archive -DestinationPath $work
    Rename-Item -LiteralPath (Join-Path $work 'llama.cpp-master') -NewName 's'
    $src=Join-Path $work 's'
    $build=Join-Path $work 'b'
    $test=Join-Path $work 'test-moe-split.exe'
    clang++ -std=c++17 -O2 -Wall -Wextra -Werror -I "$src/src" "$src/tests/test-localagent-moe-split.cpp" -o $test
    CheckExit 'MoE split test compilation'
    & $test
    CheckExit 'MoE split test'
    cmake -S $src -B $build -G 'Ninja Multi-Config' `
      "-DCMAKE_TOOLCHAIN_FILE=$src/cmake/x64-windows-llvm.cmake" `
      -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON `
      -DLLAMA_BUILD_COMMIT=62e9a6c-localagent-fix1 `
      -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_VULKAN=ON `
      -DGGML_CPU=ON -DGGML_CPU_ALL_VARIANTS=OFF -DGGML_AVX2=ON -DGGML_FMA=ON -DGGML_F16C=ON `
      -DGGML_OPENMP=ON -DGGML_OPENMP_FETCH=ON -DLLAMA_BUILD_COMMON=ON -DLLAMA_BUILD_SERVER=ON `
      -DLLAMA_BUILD_TOOLS=ON -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_APP=OFF `
      -DLLAMA_BUILD_BORINGSSL=ON -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF
    CheckExit 'CMake configure'
    cmake --build $build --config Release --target llama-server ggml-vulkan ggml-cpu -j 4
    CheckExit 'Windows Vulkan compilation'
    $bin=Join-Path $build 'bin\Release'
    $dest=Join-Path $work 'package\vulkan'
    New-Item -ItemType Directory -Force $dest | Out-Null
    Get-ChildItem $bin -File | Where-Object { $_.Extension -in '.dll','.exe' } | Copy-Item -Destination $dest
    foreach ($f in @('llama-server.exe','llama.dll','ggml.dll','ggml-base.dll','ggml-vulkan.dll','ggml-cpu.dll','mtmd.dll','libomp.dll')) {
        if (!(Test-Path "$dest\$f")) { throw "Missing runtime: $f" }
    }
    python "$PSScriptRoot\engine_build_smoke.py" $dest
    CheckExit 'Server help and version'
    Copy-Item "$src\LICENSE" "$dest\LICENSE-llama.cpp.txt"
    Copy-Item "$bin\LICENSE-LLVM-OpenMP" "$dest\LICENSE-LLVM-OpenMP"
    # Flatten license files to keep manifest and runtime layout deterministic.
    Get-ChildItem "$src\licenses" -File | ForEach-Object { Copy-Item $_.FullName (Join-Path $dest ('upstream-'+$_.Name)) }
    python -c "from engine_bundle import make_manifest,verify; import sys; p=sys.argv[1]; make_manifest(p); assert verify(p)" $dest
    CheckExit 'Engine manifest'
    $bundle=Join-Path $PSScriptRoot 'engine_bundle'
    if (Test-Path $bundle) { Remove-Item -LiteralPath $bundle -Recurse -Force }
    Move-Item (Join-Path $work 'package') $bundle
    Write-Host 'Patched engine bundled; GPU runtime still requires Radeon VII acceptance test.'
} finally { Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue }
