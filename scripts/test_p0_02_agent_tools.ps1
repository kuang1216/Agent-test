# scripts/test_p0_02_agent_tools.ps1
# P0 test: Planner + Executor + ToolRegistry integration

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

function Invoke-AgentRun {
    param(
        [string]$Title,
        [string]$Prompt
    )

    $body = @{
        title  = $Title
        prompt = $Prompt
    } | ConvertTo-Json -Compress

    $task = Invoke-RestMethod `
        -Uri "$BaseUrl/api/tasks" `
        -Method Post `
        -Headers @{ "X-User-Id" = $UserId } `
        -ContentType "application/json" `
        -Body $body

    Assert-True ([bool]$task.id) "task.id is empty."

    $run = Invoke-RestMethod `
        -Uri "$BaseUrl/api/tasks/$($task.id)/run" `
        -Method Post `
        -Headers @{ "X-User-Id" = $UserId }

    Assert-True ([bool]$run.run_id) "run.run_id is empty."

    $runDetail = $null

    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500

        $runDetail = Invoke-RestMethod `
            -Uri "$BaseUrl/api/runs/$($run.run_id)" `
            -Method Get `
            -Headers @{ "X-User-Id" = $UserId }

        if ($runDetail.status -in @("completed", "failed")) {
            break
        }
    }

    $events = Invoke-RestMethod `
        -Uri "$BaseUrl/api/runs/$($run.run_id)/events" `
        -Method Get `
        -Headers @{ "X-User-Id" = $UserId }

    return @{
        task   = $task
        run    = $run
        detail = $runDetail
        events = $events
    }
}

function Get-ToolNames {
    param($Events)

    return @(
        $Events.events |
            Where-Object { $_.type -eq "tool.call" } |
            ForEach-Object { $_.tool_name }
    )
}

Write-Host "1. Check health..."
$health = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get
Assert-True ($health.status -eq "ok") "health check failed."
$health | ConvertTo-Json -Depth 10

$sku = Get-FixtureSku
Write-Host ""
Write-Host "Using fixture SKU: $sku"

Write-Host ""
Write-Host "2. Test approval-draft path..."

$approvalCase = Invoke-AgentRun `
    -Title "$sku inventory anomaly approval draft" `
    -Prompt "Create approval draft for $sku inventory anomaly and replenishment."

$approvalDetail = $approvalCase.detail
$approvalEvents = $approvalCase.events
$approvalToolNames = Get-ToolNames $approvalEvents

Write-Host "Approval run detail:"
$approvalDetail | ConvertTo-Json -Depth 20

Write-Host "Approval tool events:"
$approvalToolNames | ConvertTo-Json -Depth 10

Assert-True ($approvalDetail.status -eq "completed") "approval run should be completed."
Assert-True ($approvalDetail.result.sku -eq $sku) "result.sku should equal fixture SKU."
Assert-True ([bool]$approvalDetail.result.supplier_risk) "supplier_risk should exist."
Assert-True ([bool]$approvalDetail.result.approval_draft_id) "approval_draft_id should exist for approval-draft path."

$expectedApprovalTools = @(
    "erp.get_inventory",
    "bi.get_sales",
    "knowledge.search",
    "supplier.get_risk",
    "oa.create_approval_draft"
)

foreach ($tool in $expectedApprovalTools) {
    Assert-True ($approvalToolNames -contains $tool) "approval path missing tool event: $tool"
}

$actualApprovalJoined = ($approvalToolNames -join " -> ")
$expectedApprovalJoined = ($expectedApprovalTools -join " -> ")
Assert-True ($actualApprovalJoined -eq $expectedApprovalJoined) "approval tool order mismatch. actual=$actualApprovalJoined expected=$expectedApprovalJoined"

Write-Host ""
Write-Host "3. Test analysis-only path..."

$analysisCase = Invoke-AgentRun `
    -Title "$sku inventory anomaly analysis" `
    -Prompt "Only analyze $sku inventory anomaly. Do not create approval draft."

$analysisDetail = $analysisCase.detail
$analysisEvents = $analysisCase.events
$analysisToolNames = Get-ToolNames $analysisEvents

Write-Host "Analysis run detail:"
$analysisDetail | ConvertTo-Json -Depth 20

Write-Host "Analysis tool events:"
$analysisToolNames | ConvertTo-Json -Depth 10

Assert-True ($analysisDetail.status -eq "completed") "analysis-only run should be completed."
Assert-True ($analysisDetail.result.sku -eq $sku) "analysis result.sku should equal fixture SKU."
Assert-True (-not $analysisDetail.result.approval_draft_id) "analysis-only path must not create approval_draft_id."
Assert-True (-not ($analysisToolNames -contains "oa.create_approval_draft")) "analysis-only path must not call OA draft tool."

$expectedAnalysisTools = @(
    "erp.get_inventory",
    "bi.get_sales",
    "knowledge.search",
    "supplier.get_risk"
)

foreach ($tool in $expectedAnalysisTools) {
    Assert-True ($analysisToolNames -contains $tool) "analysis path missing tool event: $tool"
}

$actualAnalysisJoined = ($analysisToolNames -join " -> ")
$expectedAnalysisJoined = ($expectedAnalysisTools -join " -> ")
Assert-True ($actualAnalysisJoined -eq $expectedAnalysisJoined) "analysis tool order mismatch. actual=$actualAnalysisJoined expected=$expectedAnalysisJoined"

Write-Host ""
Write-Host "P0 Planner + Executor tool-chain test passed."