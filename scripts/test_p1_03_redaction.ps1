# scripts/test_p1_03_redaction.ps1
# P1 test: sensitive fields must not appear in API responses, events, or audit logs.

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

function U {
    param([string]$Escaped)
    return [System.Text.RegularExpressions.Regex]::Unescape($Escaped)
}

function Assert-NoSensitiveText {
    param(
        [object]$Value,
        [string]$Label
    )

    $text = $Value | ConvertTo-Json -Depth 50 -Compress

    $blocked = @(
        "vendor_secret",
        "unit_cost_usd",
        "credential",
        "credentials",
        "password",
        "api_key",
        "private_key",
        "access_key",
        "contract_secret",
        "internal_contract_terms",
        "supplier_rebate",
        "internal_rebate",
        "debug",
        "candidate_note",
        "traceback",
        "stack_trace",
        "raw_exception",

        # Chinese sensitive markers, written as Unicode escapes to avoid PS1 encoding issues.
        (U "\u4f9b\u5e94\u5546\u5185\u90e8\u8fd4\u5229"), # 供应商内部返利
        (U "\u5408\u540c\u673a\u5bc6"),                 # 合同机密
        (U "\u5185\u90e8\u5408\u540c\u6761\u6b3e"),     # 内部合同条款
        (U "\u51ed\u8bc1"),                             # 凭证
        (U "\u539f\u59cb\u5f02\u5e38\u5806\u6808")      # 原始异常堆栈
    )

    foreach ($item in $blocked) {
        Assert-True (-not $text.Contains($item)) "$Label contains sensitive marker: $item"
    }
}

Write-Host "1. Check health..."
$health = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/health" `
    -UserId "alice"

Assert-True ($health.status -eq "ok") "health check failed."

$sku = Get-FixtureSku
Write-Host "Using fixture SKU: $sku"

Write-Host ""
Write-Host "2. Create and run approval task..."

$task = Invoke-JsonPostUtf8 `
    -Uri "$BaseUrl/api/tasks" `
    -UserId "alice" `
    -Body @{
        title = "$sku redaction approval test"
        prompt = "Create approval draft for $sku inventory anomaly and replenishment."
    }

$run = Invoke-EmptyPostUtf8 `
    -Uri "$BaseUrl/api/tasks/$($task.id)/run" `
    -UserId "alice"

$detail = Wait-RunFinished `
    -RunId $run.run_id `
    -UserId "alice"

Assert-True ($detail.status -eq "completed") "run should complete."

Write-Host ""
Write-Host "3. Check run detail redaction..."
Assert-NoSensitiveText $detail "run detail"

Write-Host ""
Write-Host "4. Check run events redaction..."

$events = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/api/runs/$($run.run_id)/events" `
    -UserId "alice"

Assert-NoSensitiveText $events "run events"

Write-Host ""
Write-Host "5. Check audit logs redaction..."

$audit = Invoke-JsonGetUtf8 `
    -Uri "$BaseUrl/api/admin/audit-logs" `
    -UserId "alice"

Assert-NoSensitiveText $audit "audit logs"

Write-Host ""
Write-Host "P1 redaction test passed."