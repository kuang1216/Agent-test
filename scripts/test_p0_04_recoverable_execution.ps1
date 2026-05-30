# scripts/test_p0_04_recoverable_execution.ps1
# P0 test: duplicate trigger + ordered events + retry success

$ErrorActionPreference = "Stop"

$BaseUrl = "http://127.0.0.1:8000"
$UserId = "alice"

function Assert-True {
    param(
        [bool]$Condition,
        [string]$Message
    )

    if (-not $Condition) {
        throw "ASSERT FAILED: $Message"
    }
}

function Get-FixtureSku {
    $erpPath = Join-Path (Get-Location) "fixtures\business\erp_inventory.json"
    $biPath = Join-Path (Get-Location) "fixtures\business\bi_sales.json"

    Assert-True (Test-Path $erpPath) "ERP fixture not found: $erpPath"
    Assert-True (Test-Path $biPath) "BI fixture not found: $biPath"

    $erpRows = Get-Content $erpPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $biRows = Get-Content $biPath -Raw -Encoding UTF8 | ConvertFrom-Json

    $biSkus = @{}
    foreach ($row in $biRows) {
        $biSkus[$row.sku] = $true
    }

    foreach ($row in $erpRows) {
        if ($row.sku -and $biSkus.ContainsKey($row.sku)) {
            return $row.sku
        }
    }

    throw "No common SKU found between ERP and BI fixtures."
}

function New-Task {
    param(
        [string]$Title,
        [string]$Prompt
    )

    $body = @{
        title  = $Title
        prompt = $Prompt
    } | ConvertTo-Json -Compress

    return Invoke-RestMethod `
        -Uri "$BaseUrl/api/tasks" `
        -Method Post `
        -Headers @{ "X-User-Id" = $UserId } `
        -ContentType "application/json" `
        -Body $body
}

function Start-Run {
    param([string]$TaskId)

    return Invoke-RestMethod `
        -Uri "$BaseUrl/api/tasks/$TaskId/run" `
        -Method Post `
        -Headers @{ "X-User-Id" = $UserId }
}

function Get-RunDetail {
    param([string]$RunId)

    return Invoke-RestMethod `
        -Uri "$BaseUrl/api/runs/$RunId" `
        -Method Get `
        -Headers @{ "X-User-Id" = $UserId }
}

function Get-RunEvents {
    param([string]$RunId)

    return Invoke-RestMethod `
        -Uri "$BaseUrl/api/runs/$RunId/events" `
        -Method Get `
        -Headers @{ "X-User-Id" = $UserId }
}

function Wait-RunFinished {
    param([string]$RunId)

    $detail = $null

    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        $detail = Get-RunDetail $RunId

        if ($detail.status -in @("completed", "failed")) {
            return $detail
        }
    }

    throw "Run did not finish in time: $RunId"
}

function Get-ToolEvents {
    param($Events)

    return @(
        $Events.events |
            Where-Object { $_.type -eq "tool.call" }
    )
}

Write-Host "1. Check health..."
$health = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get
Assert-True ($health.status -eq "ok") "health check failed."

$sku = Get-FixtureSku
Write-Host "Using fixture SKU: $sku"

Write-Host ""
Write-Host "2. Test duplicate trigger..."

$task = New-Task `
    -Title "$sku duplicate trigger recoverable test" `
    -Prompt "Create approval draft for $sku inventory anomaly and replenishment."

$run1 = Start-Run $task.id
$run2 = Start-Run $task.id

Write-Host "run1 = $($run1.run_id), status = $($run1.status)"
Write-Host "run2 = $($run2.run_id), status = $($run2.status)"

Assert-True ($run1.run_id -eq $run2.run_id) "duplicate trigger should return the same active run_id."

$detail = Wait-RunFinished $run1.run_id

Assert-True ($detail.status -eq "completed") "duplicate-trigger run should complete."
Assert-True ([bool]$detail.result.approval_draft_id) "approval draft should exist."

$run3 = Start-Run $task.id

Write-Host "run3 = $($run3.run_id), status = $($run3.status)"

Assert-True ($run3.run_id -eq $run1.run_id) "trigger after completed should reuse completed run_id."
Assert-True ($run3.status -eq "completed") "trigger after completed should return completed status."

Write-Host ""
Write-Host "3. Test ordered tool events..."

$events = Get-RunEvents $run1.run_id
$toolEvents = Get-ToolEvents $events
$toolNames = @($toolEvents | ForEach-Object { $_.tool_name })

$expectedTools = @(
    "erp.get_inventory",
    "bi.get_sales",
    "knowledge.search",
    "supplier.get_risk",
    "oa.create_approval_draft"
)

$actualJoined = ($toolNames -join " -> ")
$expectedJoined = ($expectedTools -join " -> ")

Write-Host "actual tools   = $actualJoined"
Write-Host "expected tools = $expectedJoined"

Assert-True ($actualJoined -eq $expectedJoined) "tool event order mismatch."

$seqs = @($events.events | ForEach-Object { $_.seq })
for ($i = 0; $i -lt $seqs.Count; $i++) {
    Assert-True ($seqs[$i] -eq ($i + 1)) "event seq should be continuous and ordered."
}

Write-Host ""
Write-Host "4. Check retry payload if transient retry is enabled..."

$supplierEvent = $toolEvents | Where-Object { $_.tool_name -eq "supplier.get_risk" } | Select-Object -First 1

Assert-True ($null -ne $supplierEvent) "supplier.get_risk event missing."
Assert-True ($supplierEvent.payload.attempts -ge 1) "supplier event should include attempts."

Write-Host "supplier attempts = $($supplierEvent.payload.attempts)"

if ($supplierEvent.payload.attempts -gt 1) {
    Assert-True ($null -ne $supplierEvent.payload.retry_errors) "retry success should include retry_errors."
    Write-Host "retry_errors:"
    $supplierEvent.payload.retry_errors | ConvertTo-Json -Depth 10
}

Write-Host ""
Write-Host "P0 recoverable execution test passed."