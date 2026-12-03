# Run any fbcrawl command, showing output in this window and appending each line to a UTF-8
# log as soon as it is printed (python -u + PYTHONUNBUFFERED: no output buffering).
#   powershell -NoExit -File scripts\run_crawl.ps1                       # crawl-file urls.txt
#   powershell -NoExit -File scripts\run_crawl.ps1 -Log demo.log crawl <url>
#   powershell -NoExit -File scripts\run_crawl.ps1 -Log demo.log resume <profile_key>
# Follow the log live from another window:  Get-Content crawl_all.log -Wait
param(
    [string]$Log = "crawl_all.log",
    [Parameter(ValueFromRemainingArguments = $true)][string[]]$FbArgs
)
if (-not $FbArgs) { $FbArgs = @("crawl-file", "urls.txt") }

Set-Location (Split-Path $PSScriptRoot -Parent)
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUNBUFFERED = "1"
$env:COLUMNS = "160"
$Host.UI.RawUI.WindowTitle = "fbcrawl $($FbArgs -join ' ')"

"=== fbcrawl $($FbArgs -join ' ') started $(Get-Date -Format s) ===" | Out-File -FilePath $Log -Encoding utf8
& .\.venv\Scripts\python.exe -u -m fbcrawl.cli @FbArgs 2>&1 | ForEach-Object {
    $line = "$_"
    Write-Host $line
    Add-Content -Path $Log -Value $line -Encoding UTF8
}
"=== finished $(Get-Date -Format s) exit $LASTEXITCODE ===" | Add-Content -Path $Log -Encoding UTF8
