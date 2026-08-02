#Requires -Version 5.1
<#
.SYNOPSIS
    Start ONLY the chat llama-server (qwen3.6-27b, :8181) that ResumeGraph
    talks to -- no LiteLLM pool, no gateway, no scheduled-workload
    resumption, no image-generation role logic, no remote workers.
    Deliberately independent of the machine's shared cluster launcher (which
    this repo does not modify) so ResumeGraph's own testing can't be
    destabilized by the rest of that stack's GPU usage.

.DESCRIPTION
    Uses the same llama-server build, model file, and proven-working launch
    args as the shared cluster launcher's chat server (read there, not copied
    from there at runtime -- this script has no dependency on that repo). If
    you change models/paths on the machine, update this file's constants
    below; it does not read the shared launcher's config.

.PARAMETER Force
    Kill whatever is already listening on :8181 before starting.

.PARAMETER NoMtp
    Disable MTP speculative decoding (falls back to plain decoding). Useful
    if the turboquant build's MTP heads misbehave.

.EXAMPLE
    .\scripts\start-chat-model.ps1
    .\scripts\start-chat-model.ps1 -Force
#>
[CmdletBinding()]
param(
    [switch]$Force,
    [switch]$NoMtp
)

$ErrorActionPreference = 'Stop'

$LlamaExe   = 'C:\mtp-turboquant\llama-cpp-turboquant-mtp_cuda13.2_vision_30\llama-server.exe'
$ChatModel  = 'C:\AI-Models\Qwen3.6-27B-Q4_K_M-MTP.gguf'
$ChatTpl    = 'C:\mtp-turboquant\llama-cpp-turboquant-mtp_cuda13.2_vision_30\3.6_chat_template-v10.jinja'
$ChatPort   = 8181
$LogDir     = Join-Path $PSScriptRoot '..\output\llm-logs'

function Test-PortListening($port) {
    return [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

if (-not (Test-Path $LlamaExe)) { throw "llama-server.exe not found at $LlamaExe" }
if (-not (Test-Path $ChatModel)) { throw "Chat model not found at $ChatModel" }

if (Test-PortListening $ChatPort) {
    if ($Force) {
        Write-Host "Port $ChatPort already listening -- killing owner (-Force)." -ForegroundColor Yellow
        Get-NetTCPConnection -State Listen -LocalPort $ChatPort | ForEach-Object {
            Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 500
    } else {
        Write-Host "Chat model already listening on 127.0.0.1:$ChatPort -- nothing to do (use -Force to restart)." -ForegroundColor DarkGray
        exit 0
    }
}

if (-not (Test-Path $LogDir)) { New-Item -ItemType Directory -Path $LogDir -Force | Out-Null }
$log = Join-Path $LogDir 'chat-model.log'

$tplArg = ''
if (Test-Path $ChatTpl) {
    $tplArg = " --chat-template-file `"$ChatTpl`""
} else {
    Write-Warning "Chat template not found at $ChatTpl; using the GGUF's embedded template."
}

$specArgs = ''
if (-not $NoMtp) {
    $specArgs = ' --spec-type mtp --spec-draft-n-max 3'
}

# chat-template-kwargs sets the SERVER-SIDE default (preserve_thinking so
# reasoning_content is available if wanted); ResumeGraph's own get_llm()
# controls thinking PER-REQUEST via extra_body, which overrides this
# default -- see src/nodes.py.
$ttkwargs = '{\"preserve_thinking\":true}'

$chatArgs = "--model `"$ChatModel`" --alias qwen3.6-27b -ngl 99 -fa on -c 65536 " +
            "--parallel 1 -ctk q8_0 -ctv turbo4 " +
            "--jinja$tplArg --chat-template-kwargs `"$ttkwargs`" " +
            "--reasoning auto --reasoning-format deepseek " +
            "--no-mmap --cache-ram 0$specArgs --port $ChatPort --host 127.0.0.1"

$env:CUDA_SCALE_LAUNCH_QUEUES = '4x'

Write-Host "Starting chat model (qwen3.6-27b, llama-server :$ChatPort) ..." -ForegroundColor Cyan
Start-Process -FilePath $LlamaExe -ArgumentList $chatArgs -WindowStyle Hidden `
    -RedirectStandardOutput $log -RedirectStandardError ($log + '.err') | Out-Null

$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
    if (Test-PortListening $ChatPort) { break }
    Start-Sleep -Milliseconds 750
}

if (Test-PortListening $ChatPort) {
    Write-Host "Chat model is listening on 127.0.0.1:$ChatPort." -ForegroundColor Green
} else {
    Write-Warning "Chat model did not begin listening on $ChatPort within 180s. Check $log"
    exit 1
}
