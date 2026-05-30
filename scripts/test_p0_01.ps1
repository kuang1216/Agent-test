# scripts/test_p0_01.ps1
# P0 smoke test: create task -> run task -> get run -> get events

$ErrorActionPreference = "Stop"

$BaseUrl = "http://127.0.0.1:8000"
$UserId = "alice"

Write-Host "1. Check status..."

$health = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get
$health | ConvertTo-Json -Depth 10

Write-Host ""
Write-Host "2. Create task..."

$body = @{
    title  = "SKU-001 inventory anomaly analysis"
    prompt = "Analyze SKU-001 inventory anomaly and generate replenishment approval suggestion."
} | ConvertTo-Json -Compress

$task = Invoke-RestMethod `
    -Uri "$BaseUrl/api/tasks" `
    -Method Post `
    -Headers @{ "X-User-Id" = $UserId } `
    -ContentType "application/json" `
    -Body $body

if (-not $task.id) {
    throw "Task creation failed: task.id is empty."
}

Write-Host "Task created."
Write-Host "task_id = $($task.id)"
$task | ConvertTo-Json -Depth 10

Write-Host ""
Write-Host "3. Run task..."

$run = Invoke-RestMethod `
    -Uri "$BaseUrl/api/tasks/$($task.id)/run" `
    -Method Post `
    -Headers @{ "X-User-Id" = $UserId }

if (-not $run.run_id) {
    throw "Run creation failed: run.run_id is empty."
}

Write-Host "Run created."
Write-Host "run_id = $($run.run_id)"
$run | ConvertTo-Json -Depth 10

Write-Host ""
Write-Host "4. Wait and get run detail..."

Start-Sleep -Seconds 1

$runDetail = Invoke-RestMethod `
    -Uri "$BaseUrl/api/runs/$($run.run_id)" `
    -Method Get `
    -Headers @{ "X-User-Id" = $UserId }

Write-Host "Run detail:"
$runDetail | ConvertTo-Json -Depth 20

Write-Host ""
Write-Host "5. Get run events..."

$events = Invoke-RestMethod `
    -Uri "$BaseUrl/api/runs/$($run.run_id)/events" `
    -Method Get `
    -Headers @{ "X-User-Id" = $UserId }

Write-Host "Run events:"
$events | ConvertTo-Json -Depth 20

Write-Host ""
Write-Host "finished."