# P5-2：產生 Video Helper Android 的正式簽章金鑰，並上傳到 GitHub（只給 repo 擁有者自己跑）
#   powershell -ExecutionPolicy Bypass -File android\tools\make_release_key.ps1
# - 金鑰和密碼只存在這台電腦的資料夾（預設 使用者資料夾\vh-android-key）和 GitHub 的 environment「android-release」，不會顯示密碼
# - 已經有金鑰就不會重做，只重新上傳（換一把金鑰＝使用者不能直接覆蓋更新，要移除重裝）
# - environment 只准 main 用，而且每次發布都要你在 GitHub 按核准，工作才拿得到金鑰
param(
    [string]$Dir = (Join-Path $HOME "vh-android-key"),
    [string]$Repo = "dadanny1122/video-helper"
)
$ErrorActionPreference = "Stop"
$OutputEncoding = New-Object System.Text.ASCIIEncoding   # 傳給 gh 的內容不能多出 BOM
$envName = "android-release"
$alias = "videohelper"

function Stop-Here([string]$msg) { Write-Host "停止：$msg" -ForegroundColor Red; exit 1 }

# ---- 找工具 ----
$keytool = $null
$cmd = Get-Command keytool -ErrorAction SilentlyContinue
if ($cmd) { $keytool = $cmd.Source }
if (-not $keytool) {
    $places = @()
    if ($env:JAVA_HOME) { $places += (Join-Path $env:JAVA_HOME "bin\keytool.exe") }
    foreach ($base in @($env:ProgramFiles, $env:LOCALAPPDATA)) {
        if ($base) {
            $places += (Join-Path $base "Android\Android Studio\jbr\bin\keytool.exe")
            $places += (Join-Path $base "Programs\Android Studio\jbr\bin\keytool.exe")
            $places += @(Get-ChildItem (Join-Path $base "Microsoft\jdk-*\bin\keytool.exe") -ErrorAction SilentlyContinue | ForEach-Object { $_.FullName })
        }
    }
    $keytool = $places | Where-Object { Test-Path $_ } | Select-Object -First 1
}
if (-not $keytool) { Stop-Here "找不到 keytool（Android Studio 或 Java 會附；可以裝微軟官方的：winget install --id Microsoft.OpenJDK.17 --exact）" }
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { Stop-Here "找不到 gh（GitHub CLI）" }
gh auth status | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Here "gh 還沒登入，先跑 gh auth login" }

# ---- 金鑰 ----
$ks = Join-Path $Dir "vh-release.p12"
$pwFile = Join-Path $Dir "password.txt"
$fpFile = Join-Path $Dir "fingerprint.txt"
$utf8 = New-Object System.Text.UTF8Encoding($false)
if ((Test-Path $ks) -and (Test-Path $pwFile)) {
    Write-Host "已經有金鑰，不重做，只重新上傳：$ks"
} elseif ((Test-Path $ks) -or (Test-Path $pwFile)) {
    Stop-Here "$Dir 裡的金鑰和密碼只剩一個，先從備份補齊，不要重做"
} else {
    New-Item -ItemType Directory -Force -Path $Dir | Out-Null
    $bytes = New-Object byte[] 24
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    $rng.GetBytes($bytes)
    $rng.Dispose()
    [IO.File]::WriteAllText($pwFile, (($bytes | ForEach-Object { $_.ToString("x2") }) -join ""), $utf8)
    $env:VH_PW = [IO.File]::ReadAllText($pwFile)
    # keytool 會把進度寫到 stderr；Windows PowerShell 5.1 在 Stop 模式下會誤當成錯誤，所以這段改看離開碼
    $ErrorActionPreference = "Continue"
    & $keytool -genkeypair -keystore $ks -storetype PKCS12 -storepass:env VH_PW -keypass:env VH_PW -alias $alias `
        -keyalg RSA -keysize 4096 -sigalg SHA256withRSA -validity 10950 -dname "CN=Video Helper Android, O=dadanny1122"
    $rc = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if (($rc -ne 0) -or -not (Test-Path $ks)) {
        Remove-Item Env:VH_PW
        if (-not (Test-Path $ks)) { Remove-Item $pwFile }
        Stop-Here "keytool 產生金鑰失敗"
    }
}

# ---- 憑證指紋（公開資訊）----
$env:VH_PW = [IO.File]::ReadAllText($pwFile).Trim()
$der = Join-Path $Dir "cert.der"
if (Test-Path $der) { Remove-Item $der }
$ErrorActionPreference = "Continue"
& $keytool -exportcert -keystore $ks -storetype PKCS12 -storepass:env VH_PW -alias $alias -file $der
$rc = $LASTEXITCODE
$ErrorActionPreference = "Stop"
if (($rc -ne 0) -or -not (Test-Path $der)) { Remove-Item Env:VH_PW; Stop-Here "讀不出憑證（密碼不對或檔案壞了）" }
$fp = (Get-FileHash -Algorithm SHA256 -Path $der).Hash.ToLower()
Remove-Item $der
[IO.File]::WriteAllText($fpFile, $fp, $utf8)

# ---- GitHub：environment、只准 main、要你核准 ----
$me = gh api user --jq .id
if ($LASTEXITCODE -ne 0) { Remove-Item Env:VH_PW; Stop-Here "讀不到 GitHub 帳號" }
$json = Join-Path $Dir "env.json"
[IO.File]::WriteAllText($json, '{"wait_timer":0,"prevent_self_review":false,"reviewers":[{"type":"User","id":' + $me + '}],"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}', $utf8)
gh api -X PUT "repos/$Repo/environments/$envName" --input $json | Out-Null
$rc = $LASTEXITCODE
Remove-Item $json
if ($rc -ne 0) { Remove-Item Env:VH_PW; Stop-Here "建立 environment 失敗" }
$branches = @(gh api "repos/$Repo/environments/$envName/deployment-branch-policies" --jq ".branch_policies[].name")
if ($LASTEXITCODE -ne 0) { Remove-Item Env:VH_PW; Stop-Here "讀不到 environment 的分支限制" }
if ($branches -notcontains "main") {
    gh api -X POST "repos/$Repo/environments/$envName/deployment-branch-policies" -f name=main | Out-Null
    if ($LASTEXITCODE -ne 0) { Remove-Item Env:VH_PW; Stop-Here "設定只准 main 失敗" }
}

# ---- 上傳（從 stdin 給，不會出現在指令紀錄）----
[Convert]::ToBase64String([IO.File]::ReadAllBytes($ks)) | gh secret set VH_KEYSTORE_B64 --env $envName --repo $Repo
$a = $LASTEXITCODE
$env:VH_PW | gh secret set VH_KEYSTORE_PASSWORD --env $envName --repo $Repo
$b = $LASTEXITCODE
Remove-Item Env:VH_PW
if (($a -ne 0) -or ($b -ne 0)) { Stop-Here "上傳 secret 失敗，重跑這個腳本就會再上傳一次" }

Write-Host ""
Write-Host "完成。" -ForegroundColor Green
Write-Host "1. 現在就備份整個資料夾 $Dir 到兩個地方（例如隨身碟和雲端硬碟）。弄丟就不能再發布可以直接覆蓋的更新。"
Write-Host "2. vh-release.p12 和 password.txt 不要貼給任何人，也不要貼給 Claude 或 CC。"
Write-Host "3. 下面這行是公開的憑證指紋，貼給 Claude："
Write-Host $fp -ForegroundColor Cyan
