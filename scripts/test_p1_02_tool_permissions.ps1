# scripts/test_p1_02_tool_permissions.ps1
# P1 test: tool boundary + permission matrix
# UTF-8 safe version for Chinese response text

$ErrorActionPreference = "Stop"

# Force UTF-8 console output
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

function Invoke-JsonPostUtf8 {
    param(
        [string]$Uri,
        [string]$UserId,
        [object]$Body
    )

    $json = $Body | ConvertTo-Json -Compress -Depth 20
    $bodyBytes = [System.Text.Encoding]::UTF8.GetBytes($json)

    try {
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
    catch {
        $errorText = Read-ErrorResponseUtf8 $_
        throw $errorText
    }
}

function Invoke-JsonGetUtf8 {
    param(
        [string]$Uri,
        [string]$UserId
    )

    try {
        $response = Invoke-WebRequest `
            -Uri $Uri `
            -Method Get `
            -Headers @{ "X-User-Id" = $UserId } `
            -UseBasicParsing

        $text = Read-Utf8ResponseText $response
        return $text | ConvertFrom-Json
    }
    catch {
        $errorText = Read-ErrorResponseUtf8 $_
        throw $errorText
    }
}

function Invoke-EmptyPostUtf8 {
    param(
        [string]$Uri,
        [string]$UserId
    )

    try {
        $response = Invoke-WebRequest `
            -Uri $Uri `
            -Method Post `
            -Headers @{ "X-User-Id" = $UserId } `
            -UseBasicParsing

        $text = Read-Utf8ResponseText $response
        return $text | ConvertFrom-Json
    }
    catch {
        $errorText = Read-ErrorResponseUtf8 $_
        throw [System.Exception]::new($errorText)
    }
}

function Read-ErrorResponseUtf8 {
    param($ErrorRecord)

    if ($null -ne $ErrorRecord.ErrorDetails -and
        -not [string]::IsNullOrWhiteSpace($ErrorRecord.ErrorDetails.Message)) {
        return $ErrorRecord.ErrorDetails.Message
    }

    $response = $ErrorRecord.Exception.Response

    if ($null -eq $response) {
        return $ErrorRecord.Exception.Message
    }

    try {
        $stream = $response.GetResponseStream()

        if ($null -eq $stream) {
            return $ErrorRecord.Exception.Message
        }

        $reader = New-Object System.IO.StreamReader(
            $stream,
            [System.Text.Encoding]::UTF8,
            $true
        )

        $text = $reader.ReadToEnd()

        if ([string]::IsNullOrWhiteSpace($text)) {
            return $ErrorRecord.Exception.Message
        }

        return $text
    }
    catch {
        return $ErrorRecord.Exception.Message
    }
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

    $detail = $null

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

function Get-ToolNames {
    param(
        [string]$RunId,
        [string]$UserId
    )

    $events = Invoke-JsonGetUtf8 `
        -Uri "$BaseUrl/api/runs/$RunId/events" `
        -UserId $UserId

    return @(
        $events.events |
            Where-Object { $_.type -eq "tool.call" } |
            ForEach-Object { $_.tool_name }
    )
}

Write-Host "1. Check health..."
$health = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/health" `
    -UserId "alice"

Assert-True ($health.status -eq "ok") "health check failed."

$sku = Get-FixtureSku
Write-Host "Using fixture SKU: $sku"

Write-Host ""
Write-Host "2. Bob analysis-only should succeed without OA..."

$bobAnalysisTask = Invoke-JsonPostUtf8 `
    -Uri "$BaseUrl/api/tasks" `
    -UserId "bob" `
    -Body @{
        title = "$sku bob analysis only"
        prompt = "Only analyze $sku inventory anomaly. Do not create approval draft."
    }

$bobAnalysisRun = Invoke-EmptyPostUtf8 `
    -Uri "$BaseUrl/api/tasks/$($bobAnalysisTask.id)/run" `
    -UserId "bob"

$bobAnalysisDetail = Wait-RunFinished `
    -RunId $bobAnalysisRun.run_id `
    -UserId "bob"

$bobAnalysisTools = Get-ToolNames `
    -RunId $bobAnalysisRun.run_id `
    -UserId "bob"

$bobAnalysisDetail | ConvertTo-Json -Depth 20

Assert-True ($bobAnalysisDetail.status -eq "completed") "bob analysis-only run should complete."
Assert-True (-not $bobAnalysisDetail.result.approval_draft_id) "bob analysis-only must not include approval_draft_id."
Assert-True (-not ($bobAnalysisTools -contains "oa.create_approval_draft")) "bob analysis-only must not call OA."

Write-Host ""
Write-Host "3. Bob create approval draft should be rejected before run creation..."

$bobApprovalTask = Invoke-JsonPostUtf8 `
    -Uri "$BaseUrl/api/tasks" `
    -UserId "bob" `
    -Body @{
        title = "$sku bob approval draft"
        prompt = "Create approval draft for $sku inventory anomaly and replenishment."
    }

$rejected = $false
$errorMessage = ""

try {
    Invoke-EmptyPostUtf8 `
        -Uri "$BaseUrl/api/tasks/$($bobApprovalTask.id)/run" `
        -UserId "bob" | Out-Null
}
catch {
    $rejected = $true

    if ($null -ne $_.Exception -and
        -not [string]::IsNullOrWhiteSpace($_.Exception.Message)) {
        $errorMessage = $_.Exception.Message
    }
    else {
        $errorMessage = [string]$_
    }

    Write-Host "Rejected response:"
    Write-Host $errorMessage
}

Assert-True ($rejected) "bob approval run should be rejected."
Assert-True ($errorMessage.Contains("tool_permission_denied")) "error should contain tool_permission_denied."
Assert-True ($errorMessage.Contains("oa:approval:write")) "error should mention oa:approval:write."

Write-Host ""
Write-Host "4. Alice create approval draft should succeed with OA..."

$aliceTask = Invoke-JsonPostUtf8 `
    -Uri "$BaseUrl/api/tasks" `
    -UserId "alice" `
    -Body @{
        title = "$sku alice approval draft"
        prompt = "Create approval draft for $sku inventory anomaly and replenishment."
    }

$aliceRun = Invoke-EmptyPostUtf8 `
    -Uri "$BaseUrl/api/tasks/$($aliceTask.id)/run" `
    -UserId "alice"

$aliceDetail = Wait-RunFinished `
    -RunId $aliceRun.run_id `
    -UserId "alice"

$aliceTools = Get-ToolNames `
    -RunId $aliceRun.run_id `
    -UserId "alice"

$aliceDetail | ConvertTo-Json -Depth 20

Assert-True ($aliceDetail.status -eq "completed") "alice approval run should complete."
Assert-True ([bool]$aliceDetail.result.approval_draft_id) "alice approval should include approval_draft_id."
Assert-True ($aliceTools -contains "oa.create_approval_draft") "alice approval should call OA."

Write-Host ""
Write-Host "P1 tool boundary + permission matrix test passed."