# TEI 部署：本地 embedding（bge-m3）+ reranker（bge-reranker-v2-m3）
# 唯一部署入口；日常启停用 docker start/stop，不要反复 docker run 重建。
#
#   .\scripts\tei_deploy.ps1
#   .\scripts\tei_deploy.ps1 -Stop
#
# 端口默认与 .env 对齐：embedding 11435、rerank 11436。
# 校验用 scripts/ops/tei_ready.py（走项目调用路径），不要手写 curl。

param(
    # 默认值与现网容器对齐（2026-11-10 核对 docker inspect）
    [string]$EmbeddingModelPath = 'D:\model\Embedding',
    [string]$RerankerModelPath = 'D:\model\Reranker',
    [string]$EmbeddingModelId = 'BAAI/bge-m3',
    [string]$RerankerModelId = 'BAAI/bge-reranker-v2-m3',
    [string]$Image = 'ghcr.io/huggingface/text-embeddings-inference:89-1.9',
    [int]$EmbeddingPort = 11435,
    [int]$RerankerPort = 11436,
    [switch]$Stop,
    [switch]$SkipVerify
)

$ErrorActionPreference = 'Stop'
$ContainerEmbed = 'tei-embedding'
$ContainerRerank = 'tei-rerank'  # 现网容器名，不要写成 tei-reranker

function Assert-Docker {
    docker version --format '{{.Server.Version}}' 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw 'Docker daemon is not available. Start Docker Desktop / Engine first.'
    }
}

function Start-TeiContainer {
    param(
        [string]$Name,
        [string]$ModelArg,
        [string]$MountSource,
        [string]$MountTarget,
        [int]$Port,
        [string[]]$ExtraArgs
    )

    $filter = 'name=^' + $Name + '$'
    $existing = @(docker ps -a --filter $filter --format '{{.Names}}')
    if ($existing -contains $Name) {
        $running = @(docker ps --filter $filter --format '{{.Names}}')
        if ($running -contains $Name) {
            Write-Host ('[skip] ' + $Name + ' already running')
        } else {
            Write-Host ('[start] ' + $Name)
            docker start $Name | Out-Null
        }
        return
    }

    Write-Host ('[create] ' + $Name + '  model=' + $ModelArg + '  port=' + $Port + ':80')
    $cmd = @(
        'run', '-d',
        '--name', $Name,
        '--gpus', 'all',
        '-p', ($Port.ToString() + ':80'),
        '--restart', 'unless-stopped',
        # 健康检查：`--restart unless-stopped` 只在**进程退出**时重启。进程卡死
        # （CUDA 死锁、队列打满、backend 崩了但 HTTP 层还在）时容器依然 Up，
        # 但服务不可用 —— 2026-11-06 出现过这种状态。有 healthcheck 后
        # `docker ps` 会显示 unhealthy，能第一时间发现，而不是等调用方报 502。
        # 注意：/health 返回 200 只代表 HTTP 层活着；模型是否加载完成由
        # start-period（180s）兜住，期间失败不计入 retries。
        '--health-cmd', 'curl -fsS -m 4 http://localhost:80/health',
        '--health-interval', '30s',
        '--health-timeout', '5s',
        '--health-retries', '3',
        '--health-start-period', '180s'
    )
    if ($MountSource) {
        if (-not (Test-Path $MountSource)) {
            throw ('Local model path not found: ' + $MountSource + '. Fix the path or use -EmbeddingModelId/-RerankerModelId for HuggingFace IDs.')
        }
        $cmd += @('-v', ($MountSource + ':' + $MountTarget))
        if ($Name -eq $ContainerRerank) {
            $cmd += @('-e', 'HF_HUB_OFFLINE=1')
        }
    }
    $cmd += $Image
    $cmd += @('--model-id', $ModelArg)
    if ($ExtraArgs) {
        $cmd += $ExtraArgs
    }
    docker @cmd | Out-Null
}

Assert-Docker

if ($Stop) {
    Write-Host ('[stop] ' + $ContainerEmbed + ' ' + $ContainerRerank)
    docker stop $ContainerEmbed $ContainerRerank 2>$null | Out-Null
    exit 0
}

# embedding: prefer local weights
$embedModelArg = $EmbeddingModelId
$embedMount = $null
$embedTarget = '/data/bge-m3'
if (Test-Path $EmbeddingModelPath) {
    $embedModelArg = $embedTarget
    $embedMount = $EmbeddingModelPath
}
Start-TeiContainer -Name $ContainerEmbed -ModelArg $embedModelArg `
    -MountSource $embedMount -MountTarget $embedTarget `
    -Port $EmbeddingPort -ExtraArgs @()

# reranker: prefer local weights; same flags as production containers
$rerankModelArg = $RerankerModelId
$rerankMount = $null
$rerankTarget = '/data/bge-reranker-v2-m3'
if (Test-Path $RerankerModelPath) {
    $rerankModelArg = $rerankTarget
    $rerankMount = $RerankerModelPath
}
Start-TeiContainer -Name $ContainerRerank -ModelArg $rerankModelArg `
    -MountSource $rerankMount -MountTarget $rerankTarget `
    -Port $RerankerPort `
    -ExtraArgs @('--dtype', 'float16', '--max-batch-tokens', '2048')

if ($SkipVerify) {
    Write-Host 'Skip verify. Wait 30-60s for model load, then run scripts/ops/tei_ready.py.'
    exit 0
}

Write-Host ''
Write-Host 'Model load takes ~30-60s. Running readiness check via scripts/ops/tei_ready.py ...'
$root = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $root 'src'
$py = Join-Path $root '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    $py = 'python'
}
& $py (Join-Path $root 'scripts\ops\tei_ready.py')
exit $LASTEXITCODE
