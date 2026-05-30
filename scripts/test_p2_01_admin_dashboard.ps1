# scripts/test_p2_01_admin_dashboard.ps1
# P2 test: admin dashboard metrics

$ErrorActionPreference = "Stop"

chcp 65001 | Out-Null
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$BaseUrl = "http://127.0.0.1:8000"

function Assert-True {
    param(
        [bool]$Condition,
        [string]$Message
    )

    if (-not $Condition) {
        throw "ASSERT FAILED: $Message"
    }
}

function Read-Utf8ResponseText {
    param($Response)

    if ($null -ne $Response.RawContentStream) {
        $stream = $Response.RawContentStream

        if ($stream.CanSeek) {
            $stream.Position = 0
        }

        $reader = New-Object System.IO.StreamReader(
            $stream,
            [System.Text.Encoding]::UTF8,
            $true
        )

        return $reader.ReadToEnd()
    }

    return [string]$Response.Content
}

function Invoke-JsonGetUtf8 {
    param(
        [string]$Uri,
        [string]$UserId
    )

    $response = Invoke-WebRequest `
        -Uri $Uri `
        -Method Get `
        -Headers @{ "X-User-Id" = $UserId } `
        -UseBasicParsing

    $text = Read-Utf8ResponseText $response
    return $text | ConvertFrom-Json
}

function Invoke-JsonPostUtf8 {
    param(
        [string]$Uri,
        [string]$UserId,
        [object]$Body
    )

    $json = $Body | ConvertTo-Json -Compress -Depth 20
    $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($json)

    $response = Invoke-WebRequest `
        -Uri $Uri `
        -Method Post `
        -Headers @{ "X-User-Id" = $UserId } `
        -ContentType "application/json; charset=utf-8" `
        -Body $bodyBytes `
        -UseBasicParsing

    $text = Read-Utf8ResponseText $response
    return $text | ConvertFrom-Json
}

function Invoke-EmptyPostUtf8 {
    param(
        [string]$Uri,
        [string]$UserId
    )

    $response = Invoke-WebRequest `
        -Uri $Uri `
        -Method Post `
        -Headers @{ "X-User-Id" = $UserId } `
        -UseBasicParsing

    $text = Read-Utf8ResponseText $response
    return $text | ConvertFrom-Json
}

function Get-FixtureSku {
    $erpPath = Join-Path (Get-Location) "fixtures\business\erp_inventory.json"
    $biPath = Join-Path (Get-Location) "fixtures\business\bi_sales.json"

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

function Wait-RunFinished {
    param(
        [string]$RunId,
        [string]$UserId
    )

    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500

        $detail = Invoke-JsonGetUtf8 `
            -Uri "$BaseUrl/api/runs/$RunId" `
            -UserId $UserId

        if ($detail.status -in @("completed", "failed")) {
            return $detail
        }
    }

    throw "Run did not finish in time: $RunId"
}

function Assert-HasProperty {
    param(
        [object]$Object,
        [string]$Name
    )

    $has = $Object.PSObject.Properties.Name -contains $Name
    Assert-True $has "dashboard missing property: $Name"
}

Write-Host "1. Check health..."
$health = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/health" `
    -UserId "alice"

Assert-True ($health.status -eq "ok") "health check failed."

$sku = Get-FixtureSku
Write-Host "Using fixture SKU: $sku"

Write-Host ""
Write-Host "2. Create sample completed run for dashboard..."

$task = Invoke-JsonPostUtf8 `
    -Uri "$BaseUrl/api/tasks" `
    -UserId "alice" `
    -Body @{
        title = "$sku dashboard sample"
        prompt = "Only analyze $sku inventory anomaly. Do not create approval draft."
    }

$run = Invoke-EmptyPostUtf8 `
    -Uri "$BaseUrl/api/tasks/$($task.id)/run" `
    -UserId "alice"

$detail = Wait-RunFinished `
    -RunId $run.run_id `
    -UserId "alice"

Assert-True ($detail.status -eq "completed") "sample run should complete."

Write-Host ""
Write-Host "3. Create permission denial clue for dashboard..."

$bobTask = Invoke-JsonPostUtf8 `
    -Uri "$BaseUrl/api/tasks" `
    -UserId "bob" `
    -Body @{
        title = "$sku dashboard permission denial"
        prompt = "Create approval draft for $sku inventory anomaly and replenishment."
    }

try {
    Invoke-EmptyPostUtf8 `
        -Uri "$BaseUrl/api/tasks/$($bobTask.id)/run" `
        -UserId "bob" | Out-Null
}
catch {
    Write-Host "Expected bob permission denial captured."
}

Write-Host ""
Write-Host "4. Read admin dashboard..."

$dashboard = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/api/admin/dashboard" `
    -UserId "alice"

$dashboard | ConvertTo-Json -Depth 20

Write-Host ""
Write-Host "5. Assert required dashboard fields..."

$requiredFields = @(
    "task_count",
    "run_count",
    "completed_count",
    "failed_count",
    "failure_rate",
    "token_cost",
    "average_run_seconds",
    "tool_call_counts",
    "recent_failures",
    "generated_at",
    "queue_health",
    "permission_denial_count",
    "permission_denials_by_action",
    "recent_permission_denials",
    "tool_call_status_counts",
    "token_cost_by_status"
)

foreach ($field in $requiredFields) {
    Assert-HasProperty $dashboard $field
}

Assert-True ($dashboard.task_count -ge 1) "task_count should be >= 1."
Assert-True ($dashboard.run_count -ge 1) "run_count should be >= 1."
Assert-True ($dashboard.completed_count -ge 1) "completed_count should be >= 1."
Assert-True ($dashboard.failure_rate -ge 0) "failure_rate should be >= 0."
Assert-True ($dashboard.token_cost -ge 0) "token_cost should be >= 0."
Assert-True ($dashboard.average_run_seconds -ge 0) "average_run_seconds should be >= 0."

Assert-True ($null -ne $dashboard.queue_health.queued_count) "queue_health.queued_count missing."
Assert-True ($null -ne $dashboard.queue_health.running_count) "queue_health.running_count missing."
Assert-True ($null -ne $dashboard.queue_health.stale_running_count) "queue_health.stale_running_count missing."

Assert-True ($dashboard.permission_denial_count -ge 1) "permission_denial_count should be >= 1 after bob denial."

$toolNames = $dashboard.tool_call_counts.PSObject.Properties.Name
Assert-True ($toolNames -contains "erp.get_inventory") "tool_call_counts should include erp.get_inventory."
Assert-True ($toolNames -contains "bi.get_sales") "tool_call_counts should include bi.get_sales."
Assert-True ($toolNames -contains "knowledge.search") "tool_call_counts should include knowledge.search."
Assert-True ($toolNames -contains "supplier.get_risk") "tool_call_counts should include supplier.get_risk."

Write-Host ""
Write-Host "P2 admin dashboard metrics test passed."