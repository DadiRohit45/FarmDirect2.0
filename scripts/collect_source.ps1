$ErrorActionPreference = "Continue"

$files = @(
    "supabase/migrations/01_schema_and_triggers.sql",
    "supabase/migrations/05_fix_registration_privilege_escalation.sql",
    "backend/api/views.py",
    "backend/api/supabase_client.py",
    "backend/api/otp_service.py",
    "backend/api/auth_middleware.py",
    "scripts/secure_backup.py"
)

# Ensure Desktop directory exists
$desktopDir = Join-Path $env:USERPROFILE "Desktop"
if (-not (Test-Path $desktopDir)) {
    New-Item -ItemType Directory -Path $desktopDir -Force | Out-Null
}

$out = Join-Path $desktopDir "FarmDirect_Actual_Source_Code.txt"
$workspaceOut = Join-Path (Get-Location) "FarmDirect_Actual_Source_Code.txt"
$artifactOut = "C:\Users\Dadi Rohit\.gemini\antigravity\brain\9c681c22-dd4b-4f86-b1ba-023f1f7af4fd\FarmDirect_Actual_Source_Code.txt"

"FARMDIRECT 2.0 — INDEPENDENT SECURITY REVIEW SOURCE" | Set-Content $out

"`n===== REPOSITORY =====" | Add-Content $out
git rev-parse --show-toplevel 2>&1 | Add-Content $out
git branch --show-current 2>&1 | Add-Content $out
git rev-parse HEAD 2>&1 | Add-Content $out

"`n===== EXACT GIT STATUS =====" | Add-Content $out
git status 2>&1 | Add-Content $out
git status --porcelain=v2 --branch 2>&1 | Add-Content $out

"`n===== ACTUAL SHA256 CHECKSUMS =====" | Add-Content $out
foreach ($f in $files) {
    if (Test-Path $f -PathType Leaf) {
        Get-FileHash $f -Algorithm SHA256 |
            ForEach-Object { "$($_.Hash)  $f" | Add-Content $out }
    } else {
        "NOT IMPLEMENTED / FILE NOT FOUND: $f" | Add-Content $out
    }
}

foreach ($f in $files) {
    "`n`n========== SOURCE: $f ==========" | Add-Content $out
    if (Test-Path $f -PathType Leaf) {
        Get-Content $f -Raw | Add-Content $out
    } else {
        "NOT IMPLEMENTED — FILE DOES NOT EXIST." | Add-Content $out
    }
}

"`n===== INVENTORY RPC AND OTP HMAC SEARCH =====" | Add-Content $out

Get-ChildItem supabase,backend,scripts -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Extension -in ".sql",".py" } |
    Select-String -Pattern "reserve_inventory|reserve_stock|inventory_reservation|CREATE OR REPLACE FUNCTION|FOR UPDATE|pg_advisory|hmac|HMAC|compare_digest|otp_hash" -Context 4,8 |
    Out-String -Width 300 |
    Add-Content $out

"`n===== END OF COLLECTION =====" | Add-Content $out

# Copy to workspace and artifact locations as well
Copy-Item -Path $out -Destination $workspaceOut -Force
Copy-Item -Path $out -Destination $artifactOut -Force

Write-Host "SOURCE COLLECTION SAVED TO: $out"
Write-Host "SOURCE COLLECTION COPIED TO WORKSPACE: $workspaceOut"
Write-Host "SOURCE COLLECTION COPIED TO ARTIFACT: $artifactOut"
