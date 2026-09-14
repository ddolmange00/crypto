#requires -Version 7.0
<#
.SYNOPSIS
Replay Lab 전판 배치를 Windows에서 데이터셋 순차 x 전략 4청크 병렬로 실행합니다.

.DESCRIPTION
실제 batch CLI가 지원하는 --runs-root/--batches-root 계약을 그대로 사용합니다. 청크 또는
취합 프로세스 하나라도 실패하거나 최종 JSON이 불완전하면 이전 성적표를
복원하고 종료 코드 1로 닫습니다. 공개 과거 데이터만 읽으며 주문/서명/runtime을 시작하지 않습니다.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0, ValueFromRemainingArguments = $true)]
    [ValidateNotNullOrEmpty()]
    [string[]]$Dataset,

    [string]$Step = $(if ([string]::IsNullOrWhiteSpace($env:STEP)) { "5m" } else { $env:STEP }),
    [string]$RunsRoot = "data/replay/runs",
    [string]$BatchOutputRoot = "data/replay/batches",
    [string]$LogRoot = "data/replay/logs/batch_pipeline",
    # 연구 계보(S05): 배치는 계보 원장 없이 돌지 않는다 — 스윕 전량이 trial 로 기록된다.
    [string]$TrialLedger = "data/replay/trials.sqlite3",
    [string]$Campaign = "replay-sweep",
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$script:RepoRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\.."))
$script:ResolvedTrialLedger = $null
$script:SourceRoot = Join-Path $script:RepoRoot "00_auto_trade\src"
$script:PipelineLog = $null

$chunks = @(
    "A5_htf_day_pullback,A6_breakdown_short_swing,A_pullback_swing,BM1_momentum_burst_scalp,BM2_vol_contraction_scalp",
    "BM3_day5m_transition_day,B_breakout_day,C1_topping_reversal_swing,C2_bear_continuation_swing,L1_fvg_reclaim_day",
    "L2_naked_poc_magnet_scalp,L3_trendline_bounce_day,L4_scalp3m_mr_scalp,RF1_band_fade_scalp,RF3_crowd_fade_scalp",
    "RF4_funding_fade_scalp,RF6_lsr_flat_funding_scalp,R_gex_reversal_scalp,S_sweep_reversal_swing"
)
$expectedStrategies = @($chunks | ForEach-Object { $_ -split "," })

function Resolve-ProjectPath {
    param([Parameter(Mandatory = $true)][string]$PathValue)

    if ([IO.Path]::IsPathFullyQualified($PathValue)) {
        return [IO.Path]::GetFullPath($PathValue)
    }
    return [IO.Path]::GetFullPath((Join-Path $script:RepoRoot $PathValue))
}

function Resolve-PythonExecutable {
    $candidates = @(
        (Join-Path $script:RepoRoot ".venv-win\Scripts\python.exe"),
        (Join-Path $script:RepoRoot ".venv\Scripts\python.exe")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            return [IO.Path]::GetFullPath($candidate)
        }
    }
    $command = Get-Command python -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($null -eq $command) {
        throw "Python을 찾지 못했습니다. .venv-win을 준비하거나 python.exe를 PATH에 추가하십시오."
    }
    return $command.Source
}

function Format-CommandArgument {
    param([Parameter(Mandatory = $true)][string]$Value)
    return "'" + $Value.Replace("'", "''") + "'"
}

function Write-PipelineStatus {
    param([Parameter(Mandatory = $true)][string]$Message)

    $line = "=== {0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Write-Host $line
    if ($null -ne $script:PipelineLog) {
        Add-Content -LiteralPath $script:PipelineLog -Value $line -Encoding utf8
    }
}

function New-BatchProcess {
    param(
        [Parameter(Mandatory = $true)][string]$Python,
        [Parameter(Mandatory = $true)][string[]]$Arguments,
        [Parameter(Mandatory = $true)][string]$StdoutPath,
        [Parameter(Mandatory = $true)][string]$StderrPath,
        [Parameter(Mandatory = $true)][string]$Label
    )

    $psi = [Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $Python
    $psi.WorkingDirectory = $script:RepoRoot
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.Environment["PYTHONPATH"] = $script:SourceRoot
    $psi.Environment["PYTHONIOENCODING"] = "utf-8"
    foreach ($argument in $Arguments) {
        [void]$psi.ArgumentList.Add($argument)
    }

    $stdoutStream = [IO.File]::Open($StdoutPath, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    $stderrStream = [IO.File]::Open($StderrPath, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::Read)
    $process = [Diagnostics.Process]::new()
    $process.StartInfo = $psi
    try {
        if (-not $process.Start()) {
            throw "프로세스를 시작하지 못했습니다: $Label"
        }
        $stdoutTask = $process.StandardOutput.BaseStream.CopyToAsync($stdoutStream)
        $stderrTask = $process.StandardError.BaseStream.CopyToAsync($stderrStream)
        return [pscustomobject]@{
            Label = $Label
            Process = $process
            StdoutTask = $stdoutTask
            StderrTask = $stderrTask
            StdoutStream = $stdoutStream
            StderrStream = $stderrStream
            StdoutPath = $StdoutPath
            StderrPath = $StderrPath
        }
    }
    catch {
        $process.Dispose()
        $stdoutStream.Dispose()
        $stderrStream.Dispose()
        throw
    }
}

function Wait-BatchProcess {
    param([Parameter(Mandatory = $true)]$Record)

    try {
        $Record.Process.WaitForExit()
        $Record.StdoutTask.GetAwaiter().GetResult()
        $Record.StderrTask.GetAwaiter().GetResult()
        return [int]$Record.Process.ExitCode
    }
    finally {
        $Record.StdoutStream.Dispose()
        $Record.StderrStream.Dispose()
        $Record.Process.Dispose()
    }
}

function Get-BatchArguments {
    param(
        [Parameter(Mandatory = $true)][string]$DatasetPath,
        [Parameter(Mandatory = $true)][string]$ResolvedRunsRoot,
        [Parameter(Mandatory = $true)][string]$BatchesRoot,
        [string]$Strategies
    )

    $arguments = @(
        "-X", "utf8", "-m", "auto_trade.research.replay.batch",
        "--dataset", $DatasetPath,
        "--step", $Step,
        "--runs-root", $ResolvedRunsRoot,
        "--batches-root", $BatchesRoot,
        "--trial-ledger", $script:ResolvedTrialLedger,
        "--campaign", $Campaign
    )
    if (-not [string]::IsNullOrWhiteSpace($Strategies)) {
        $arguments += @("--strategies", $Strategies)
    }
    return $arguments
}

function Assert-FinalBatch {
    param(
        [Parameter(Mandatory = $true)][string]$OutputPath,
        [Parameter(Mandatory = $true)]$Manifest,
        [Parameter(Mandatory = $true)][datetime]$AggregateStartedUtc
    )

    if (-not (Test-Path -LiteralPath $OutputPath -PathType Leaf)) {
        throw "최종 성적표가 생성되지 않았습니다: $OutputPath"
    }
    $item = Get-Item -LiteralPath $OutputPath
    if ($item.LastWriteTimeUtc -lt $AggregateStartedUtc) {
        throw "최종 성적표가 이번 취합에서 갱신되지 않았습니다: $OutputPath"
    }
    try {
        $document = Get-Content -LiteralPath $OutputPath -Raw -Encoding utf8 | ConvertFrom-Json -Depth 50
    }
    catch {
        throw "최종 성적표 JSON을 읽을 수 없습니다: $OutputPath ($($_.Exception.Message))"
    }
    if ([string]$document.dataset_id -ne [string]$Manifest.dataset_id -or
        [string]$document.dataset_digest -ne [string]$Manifest.digest -or
        [string]$document.step_interval -ne $Step) {
        throw "최종 성적표의 dataset/digest/step이 입력 manifest와 다릅니다: $OutputPath"
    }

    $rows = @($document.rows)
    $actualIds = @($rows | ForEach-Object { [string]$_.strategy_id })
    $missing = @($expectedStrategies | Where-Object { $_ -notin $actualIds })
    $unexpected = @($actualIds | Where-Object { $_ -notin $expectedStrategies })
    $duplicates = @($actualIds | Group-Object | Where-Object Count -gt 1 | ForEach-Object Name)
    if ($rows.Count -ne $expectedStrategies.Count -or $missing.Count -or $unexpected.Count -or $duplicates.Count) {
        throw ("최종 성적표 전략 집합 불일치: rows={0}, missing={1}, unexpected={2}, duplicates={3}" -f
            $rows.Count, ($missing -join ","), ($unexpected -join ","), ($duplicates -join ","))
    }

    $rowFailures = @()
    foreach ($row in $rows) {
        foreach ($field in @("error", "quant_error", "snapshot_error")) {
            $property = $row.PSObject.Properties[$field]
            if ($null -ne $property -and -not [string]::IsNullOrWhiteSpace([string]$property.Value)) {
                $rowFailures += "{0}:{1}={2}" -f $row.strategy_id, $field, $property.Value
            }
        }
    }
    if ($rowFailures.Count) {
        throw "최종 성적표에 실패 행이 있습니다: $($rowFailures -join ' | ')"
    }
}

function Restore-PreviousBatch {
    param(
        [Parameter(Mandatory = $true)][string]$OutputPath,
        [string]$BackupPath,
        [Parameter(Mandatory = $true)][string]$FailedPath
    )

    if (Test-Path -LiteralPath $OutputPath -PathType Leaf) {
        Move-Item -LiteralPath $OutputPath -Destination $FailedPath -Force
        Write-PipelineStatus "failed partial output preserved: $FailedPath"
    }
    if (-not [string]::IsNullOrWhiteSpace($BackupPath) -and (Test-Path -LiteralPath $BackupPath -PathType Leaf)) {
        Copy-Item -LiteralPath $BackupPath -Destination $OutputPath -Force
        Write-PipelineStatus "previous complete output restored: $OutputPath"
    }
}

try {
    if (-not (Test-Path -LiteralPath $script:SourceRoot -PathType Container)) {
        throw "auto_trade source root가 없습니다: $script:SourceRoot"
    }
    if ($chunks.Count -ne 4 -or $expectedStrategies.Count -ne 19 -or
        (@($expectedStrategies | Select-Object -Unique).Count -ne $expectedStrategies.Count)) {
        throw "내장 전략 청크 계약이 깨졌습니다(4청크/19고유전략 필요)."
    }
    if ($Step -notmatch "^[A-Za-z0-9._-]+$") {
        throw "안전하지 않은 step 값입니다: $Step"
    }

    $python = Resolve-PythonExecutable
    $resolvedRunsRoot = Resolve-ProjectPath $RunsRoot
    $resolvedBatchRoot = Resolve-ProjectPath $BatchOutputRoot
    $resolvedLogRoot = Resolve-ProjectPath $LogRoot
    $script:ResolvedTrialLedger = Resolve-ProjectPath $TrialLedger

    $seenDatasetIds = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $contexts = @()
    foreach ($datasetValue in $Dataset) {
        $datasetPath = Resolve-ProjectPath $datasetValue
        if (-not (Test-Path -LiteralPath $datasetPath -PathType Container)) {
            throw "데이터셋 디렉터리가 없습니다: $datasetPath"
        }
        $manifestPath = Join-Path $datasetPath "manifest.json"
        if (-not (Test-Path -LiteralPath $manifestPath -PathType Leaf)) {
            throw "데이터셋 manifest가 없습니다: $manifestPath"
        }
        try {
            $manifest = Get-Content -LiteralPath $manifestPath -Raw -Encoding utf8 | ConvertFrom-Json -Depth 50
        }
        catch {
            throw "데이터셋 manifest JSON이 유효하지 않습니다: $manifestPath ($($_.Exception.Message))"
        }
        $datasetId = [string]$manifest.dataset_id
        if ($datasetId -notmatch "^[A-Za-z0-9][A-Za-z0-9._-]*$") {
            throw "manifest dataset_id가 비어 있거나 안전하지 않습니다: $datasetId"
        }
        if ([string]::IsNullOrWhiteSpace([string]$manifest.digest)) {
            throw "manifest digest가 없습니다: $manifestPath"
        }
        $intervals = @($manifest.intervals | ForEach-Object { [string]$_ })
        if ($Step -notin $intervals) {
            throw "manifest에 step=$Step interval이 없습니다: $manifestPath"
        }
        if (-not $seenDatasetIds.Add($datasetId)) {
            throw "중복 dataset_id는 같은 출력 파일을 덮어씁니다: $datasetId"
        }
        $contexts += [pscustomobject]@{
            DatasetPath = $datasetPath
            DatasetId = $datasetId
            Manifest = $manifest
            OutputPath = Join-Path $resolvedBatchRoot ("{0}__{1}.json" -f $datasetId, $Step)
        }
    }

    $runStamp = Get-Date -Format "yyyyMMdd_HHmmss"
    $pipelineLogDir = Join-Path $resolvedLogRoot $runStamp
    if (-not $DryRun) {
        [void](New-Item -ItemType Directory -Path $resolvedRunsRoot -Force)
        [void](New-Item -ItemType Directory -Path $resolvedBatchRoot -Force)
        [void](New-Item -ItemType Directory -Path $pipelineLogDir -Force)
        $script:PipelineLog = Join-Path $pipelineLogDir "pipeline.log"
    }

    Write-PipelineStatus "python: $python"
    Write-PipelineStatus "runs root: $resolvedRunsRoot"
    Write-PipelineStatus "batch output root (CLI fixed): $resolvedBatchRoot"
    Write-PipelineStatus "logs: $pipelineLogDir"
    if ($DryRun) {
        Write-PipelineStatus "DRY RUN — Python process/network/5-year replay will not start"
    }

    foreach ($context in $contexts) {
        Write-PipelineStatus "dataset: $($context.DatasetPath) (id=$($context.DatasetId), step=$Step)"
        if ($DryRun) {
            for ($index = 0; $index -lt $chunks.Count; $index++) {
                $chunkOutput = Join-Path $pipelineLogDir ("chunk-output-{0:D2}" -f ($index + 1))
                $arguments = Get-BatchArguments -DatasetPath $context.DatasetPath -ResolvedRunsRoot $resolvedRunsRoot -BatchesRoot $chunkOutput -Strategies $chunks[$index]
                $display = (@($python) + $arguments | ForEach-Object { Format-CommandArgument $_ }) -join " "
                Write-PipelineStatus "DRY RUN chunk $($index + 1)/4: $display"
            }
            $aggregateArguments = Get-BatchArguments -DatasetPath $context.DatasetPath -ResolvedRunsRoot $resolvedRunsRoot -BatchesRoot $resolvedBatchRoot
            $aggregateDisplay = (@($python) + $aggregateArguments | ForEach-Object { Format-CommandArgument $_ }) -join " "
            Write-PipelineStatus "DRY RUN aggregate: $aggregateDisplay"
            Write-PipelineStatus "DRY RUN expected output: $($context.OutputPath)"
            continue
        }

        $backupPath = $null
        if (Test-Path -LiteralPath $context.OutputPath -PathType Leaf) {
            $backupPath = Join-Path $pipelineLogDir ("{0}.previous.json" -f $context.DatasetId)
            Copy-Item -LiteralPath $context.OutputPath -Destination $backupPath
        }
        $failedPath = Join-Path $pipelineLogDir ("{0}.failed-partial.json" -f $context.DatasetId)
        $datasetSucceeded = $false
        try {
            $records = @()
            try {
                for ($index = 0; $index -lt $chunks.Count; $index++) {
                    $label = "chunk-{0:D2}" -f ($index + 1)
                    $stdoutPath = Join-Path $pipelineLogDir ("{0}.{1}.stdout.log" -f $context.DatasetId, $label)
                    $stderrPath = Join-Path $pipelineLogDir ("{0}.{1}.stderr.log" -f $context.DatasetId, $label)
                    $chunkOutput = Join-Path $pipelineLogDir ("chunk-output-{0:D2}" -f ($index + 1))
                    $arguments = Get-BatchArguments -DatasetPath $context.DatasetPath -ResolvedRunsRoot $resolvedRunsRoot -BatchesRoot $chunkOutput -Strategies $chunks[$index]
                    $records += New-BatchProcess -Python $python -Arguments $arguments -StdoutPath $stdoutPath -StderrPath $stderrPath -Label $label
                }
            }
            catch {
                $startError = $_
                foreach ($record in $records) {
                    try {
                        if (-not $record.Process.HasExited) {
                            $record.Process.Kill($true)
                        }
                    } catch { }
                    try { [void](Wait-BatchProcess $record) } catch { }
                }
                throw $startError
            }

            $chunkFailures = @()
            foreach ($record in $records) {
                try {
                    $exitCode = Wait-BatchProcess $record
                    Write-PipelineStatus "$($context.DatasetId) $($record.Label) exit=$exitCode stdout=$($record.StdoutPath) stderr=$($record.StderrPath)"
                    if ($exitCode -ne 0) {
                        $chunkFailures += "$($record.Label)=$exitCode"
                    }
                }
                catch {
                    $chunkFailures += "$($record.Label)=wait-error"
                    Write-PipelineStatus "$($context.DatasetId) $($record.Label) wait-error=$($_.Exception.Message)"
                }
            }
            if ($chunkFailures.Count) {
                throw "청크 프로세스 실패: $($chunkFailures -join ', ')"
            }

            $aggregateStdout = Join-Path $pipelineLogDir ("{0}.aggregate.stdout.log" -f $context.DatasetId)
            $aggregateStderr = Join-Path $pipelineLogDir ("{0}.aggregate.stderr.log" -f $context.DatasetId)
            $aggregateArguments = Get-BatchArguments -DatasetPath $context.DatasetPath -ResolvedRunsRoot $resolvedRunsRoot -BatchesRoot $resolvedBatchRoot
            $aggregateStartedUtc = [datetime]::UtcNow
            $aggregate = New-BatchProcess -Python $python -Arguments $aggregateArguments -StdoutPath $aggregateStdout -StderrPath $aggregateStderr -Label "aggregate"
            $aggregateExit = Wait-BatchProcess $aggregate
            Write-PipelineStatus "$($context.DatasetId) aggregate exit=$aggregateExit stdout=$aggregateStdout stderr=$aggregateStderr"
            if ($aggregateExit -ne 0) {
                throw "취합 프로세스 실패: exit=$aggregateExit"
            }
            Assert-FinalBatch -OutputPath $context.OutputPath -Manifest $context.Manifest -AggregateStartedUtc $aggregateStartedUtc
            $datasetSucceeded = $true
            Write-PipelineStatus "dataset complete: $($context.DatasetId) output=$($context.OutputPath)"
        }
        finally {
            if (-not $datasetSucceeded) {
                Restore-PreviousBatch -OutputPath $context.OutputPath -BackupPath $backupPath -FailedPath $failedPath
            }
        }
    }

    Write-PipelineStatus $(if ($DryRun) { "DRY RUN COMPLETE" } else { "PIPELINE COMPLETE" })
    exit 0
}
catch {
    Write-Error $_
    exit 1
}
