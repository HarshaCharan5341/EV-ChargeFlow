$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
$Build = Join-Path $Root 'build'
New-Item -ItemType Directory -Force -Path $Build | Out-Null
$Sources = @('main.cpp','dijkstra.cpp','astar.cpp','scheduler.cpp','min_cost_flow.cpp','energy_optimizer.cpp','recommender.cpp') | ForEach-Object { Join-Path $Root "cpp_engine/src/$_" }
$Compiler = Get-Command g++ -ErrorAction SilentlyContinue
if (-not $Compiler) { throw 'Install CMake and a C++17 compiler (g++ or MSVC), then retry.' }
& $Compiler.Source -std=c++17 -O2 -static-libgcc -static-libstdc++ -Wall -Wextra -Wpedantic "-I$(Join-Path $Root 'cpp_engine/include')" @Sources -o (Join-Path $Build 'chargeflow_engine.exe')
if ($LASTEXITCODE -ne 0) { throw 'C++ engine compilation failed.' }
Write-Host "Built $Build\chargeflow_engine.exe"
