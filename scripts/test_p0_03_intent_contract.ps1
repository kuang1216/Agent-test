# scripts/test_p0_03_intent_contract.ps1
# P0 test: deterministic intent interpretation + result compatibility contract

$ErrorActionPreference = "Stop"

chcp 65001 | Out-Null
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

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

    $task = Invoke-JsonPostUtf8 `
        -Uri "$BaseUrl/api/tasks" `
        -UserId $UserId `
        -Body @{
            title  = $Title
            prompt = $Prompt
        }

    Assert-True ([bool]$task.id) "task.id is empty."

    $run = Invoke-EmptyPostUtf8 `
        -Uri "$BaseUrl/api/tasks/$($task.id)/run" `
        -UserId $UserId

    Assert-True ([bool]$run.run_id) "run.run_id is empty."

    $runDetail = $null

    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500

        $runDetail = Invoke-JsonGetUtf8 `
            -Uri "$BaseUrl/api/runs/$($run.run_id)" `
            -UserId $UserId

        if ($runDetail.status -in @("completed", "failed")) {
            break
        }
    }

    $events = Invoke-JsonGetUtf8 `
        -Uri "$BaseUrl/api/runs/$($run.run_id)/events" `
        -UserId $UserId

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

function Assert-HasProperty {
    param(
        [object]$Object,
        [string]$Name
    )

    $has = $Object.PSObject.Properties.Name -contains $Name
    Assert-True $has "missing property: $Name"
}

function Assert-CompatibleResultFields {
    param($Result)

    Assert-HasProperty $Result "sku"
    Assert-HasProperty $Result "warehouse"
    Assert-HasProperty $Result "stock_gap"
    Assert-HasProperty $Result "forecast_units_next_14d"
    Assert-HasProperty $Result "supplier_risk"
    Assert-HasProperty $Result "citations"
    Assert-HasProperty $Result "recommended_action"

    Assert-HasProperty $Result "business_intent"
    Assert-HasProperty $Result "intent_explanation"
    Assert-HasProperty $Result "requires_approval_draft"
}

Write-Host "1. Check health..."

$health = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/health" `
    -UserId $UserId

Assert-True ($health.status -eq "ok") "health check failed."

$sku = Get-FixtureSku
Write-Host "Using fixture SKU: $sku"

Write-Host ""
Write-Host "2. Test analysis-only intent..."

$analysisCase = Invoke-AgentRun `
    -Title "$sku inventory analysis only" `
    -Prompt "Only analyze $sku inventory anomaly. Do not create approval draft."

$analysisDetail = $analysisCase.detail
$analysisTools = Get-ToolNames $analysisCase.events

$analysisDetail | ConvertTo-Json -Depth 20

Assert-True ($analysisDetail.status -eq "completed") "analysis run should be completed."
Assert-CompatibleResultFields $analysisDetail.result
Assert-True ($analysisDetail.result.business_intent -eq "analysis_only") "analysis business_intent mismatch."
Assert-True ($analysisDetail.result.recommended_action -eq "analyze_inventory_anomaly") "analysis recommended_action mismatch."
Assert-True ($analysisDetail.result.requires_approval_draft -eq $false) "analysis requires_approval_draft should be false."
Assert-True (-not $analysisDetail.result.approval_draft_id) "analysis must not include approval_draft_id."
Assert-True (-not $analysisDetail.result.approval_recommendation_text) "analysis should not include approval_recommendation_text."
Assert-True (-not ($analysisTools -contains "oa.create_approval_draft")) "analysis must not call OA."

Write-Host ""
Write-Host "3. Test recommendation-text intent..."

$recommendationCase = Invoke-AgentRun `
    -Title "$sku replenishment recommendation text" `
    -Prompt "Generate replenishment approval suggestion text for $sku inventory anomaly."

$recommendationDetail = $recommendationCase.detail
$recommendationTools = Get-ToolNames $recommendationCase.events

$recommendationDetail | ConvertTo-Json -Depth 20

Assert-True ($recommendationDetail.status -eq "completed") "recommendation run should be completed."
Assert-CompatibleResultFields $recommendationDetail.result
Assert-True ($recommendationDetail.result.business_intent -eq "recommendation_text") "recommendation business_intent mismatch."
Assert-True ($recommendationDetail.result.recommended_action -eq "generate_replenishment_recommendation") "recommendation recommended_action mismatch."
Assert-True ($recommendationDetail.result.requires_approval_draft -eq $false) "recommendation requires_approval_draft should be false."
Assert-True ([bool]$recommendationDetail.result.approval_recommendation_text) "recommendation should include approval_recommendation_text."
Assert-True (-not $recommendationDetail.result.approval_draft_id) "recommendation must not include approval_draft_id."
Assert-True (-not ($recommendationTools -contains "oa.create_approval_draft")) "recommendation must not call OA."

Write-Host ""
Write-Host "4. Test create-approval-draft intent..."

$approvalCase = Invoke-AgentRun `
    -Title "$sku approval draft" `
    -Prompt "Create approval draft for $sku inventory anomaly and replenishment."

$approvalDetail = $approvalCase.detail
$approvalTools = Get-ToolNames $approvalCase.events

$approvalDetail | ConvertTo-Json -Depth 20

Assert-True ($approvalDetail.status -eq "completed") "approval run should be completed."
Assert-CompatibleResultFields $approvalDetail.result
Assert-True ($approvalDetail.result.business_intent -eq "create_approval_draft") "approval business_intent mismatch."
Assert-True ($approvalDetail.result.recommended_action -eq "create_replenishment_approval") "approval recommended_action mismatch."
Assert-True ($approvalDetail.result.requires_approval_draft -eq $true) "approval requires_approval_draft should be true."
Assert-True ([bool]$approvalDetail.result.approval_recommendation_text) "approval should include approval_recommendation_text."
Assert-True ([bool]$approvalDetail.result.approval_draft_id) "approval should include approval_draft_id."
Assert-True ($approvalTools -contains "oa.create_approval_draft") "approval should call OA."

Write-Host ""
Write-Host "P0 intent ambiguity + compatibility contract test passed."