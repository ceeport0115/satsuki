# ============================================================
#  修好 Claude 桌面版：關掉「讓瀏覽器自己亂開網頁」
#
#  作法：把 %APPDATA%\Claude\claude_desktop_config.json 裡的
#        "allowAllBrowserActions": true  改成  false
#
#  存檔規則（不要動）：
#    - 這個檔必須存成 UTF-8 with BOM，Windows PowerShell 5.1
#      才讀得懂裡面的中文，不然整份會變亂碼甚至語法錯誤。
#    - 換行必須是 CRLF。
# ============================================================

$ErrorActionPreference = 'Stop'

try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}

function Say([string]$m, [string]$c = 'Gray') { Write-Host $m -ForegroundColor $c }

# 把設定檔讀成字串，並記住原本有沒有 BOM（寫回去要一模一樣）
function Read-CfgText([string]$path, [ref]$hasBom) {
    $bytes = [IO.File]::ReadAllBytes($path)
    $bom = ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF)
    $hasBom.Value = $bom
    $text = [Text.Encoding]::UTF8.GetString($bytes)
    if ($bom) { $text = $text.Substring(1) }
    return $text
}

$exitCode = 0

try {
    Say ''
    Say '==========================================' Cyan
    Say '  修好 Claude 桌面版 - 瀏覽器設定'         Cyan
    Say '==========================================' Cyan
    Say ''

    $cfg = Join-Path $env:APPDATA 'Claude\claude_desktop_config.json'

    if (-not (Test-Path -LiteralPath $cfg)) {
        Say "找不到設定檔：$cfg" Red
        Say '（Claude 桌面版可能沒裝在這個帳號下，或還沒建過設定檔）' Red
        exit 1
    }

    # ---- 1. 確認 Claude 已經完全關閉 ----------------------------
    Say '[1/5] 檢查 Claude 桌面版是否已關閉...'
    $waited = 0
    while ($true) {
        $procs = @(Get-Process -Name 'claude' -ErrorAction SilentlyContinue)
        if ($procs.Count -eq 0) { break }

        if ($waited -eq 0) {
            Say ''
            Say "      [!] Claude 桌面版還在跑（$($procs.Count) 個行程）。" Yellow
            Say '      請先完全關閉它：右下角工作列圖示按右鍵 -> 結束/Quit，' Yellow
            Say '      或按 Ctrl+Shift+Esc 開工作管理員把 Claude 全部結束工作。' Yellow
            Say ''
            Say '      關好之後這個視窗會自己往下跑，不用重開。' Gray
            Say ''
        }
        Start-Sleep -Seconds 2
        $waited += 2
        if ($waited % 20 -eq 0) {
            $n = @(Get-Process -Name 'claude' -ErrorAction SilentlyContinue).Count
            Say "      ...還在等（剩 $n 個 claude 行程）" DarkGray
        }
        if ($waited -ge 600) {
            Say ''
            Say '      等太久了，先不改。關掉 Claude 之後再雙擊一次這個檔案就好。' Red
            exit 1
        }
    }
    Say '      [OK] Claude 已關閉' Green

    # ---- 2. 讀檔（保留原本的編碼與 BOM）--------------------------
    Say '[2/5] 讀取設定檔...'
    Say "      $cfg" DarkGray
    $hasBom = $false
    $text = Read-CfgText $cfg ([ref]$hasBom)
    $origBytes = [IO.File]::ReadAllBytes($cfg)
    Say "      [OK] 讀到 $($origBytes.Length) bytes（BOM: $(if($hasBom){'有'}else{'無'})）" Green

    # 動之前先確認原檔本來就是合法 JSON，壞的檔不碰
    try {
        $null = $text | ConvertFrom-Json
    } catch {
        Say '      [X] 原本的設定檔就不是合法 JSON，姐姐不動它，免得越修越糟。' Red
        Say "          錯誤：$($_.Exception.Message)" DarkGray
        exit 1
    }

    # ---- 3. 檢查目前狀態 -----------------------------------------
    Say '[3/5] 檢查目前設定...'
    $pattern = '"allowAllBrowserActions"\s*:\s*(true|false)'
    $found = [regex]::Matches($text, $pattern)

    if ($found.Count -eq 0) {
        Say '      這個設定檔裡沒有 allowAllBrowserActions 這一項。' Yellow
        Say '      代表它還是預設值，沒有東西可以改。' Yellow
        exit 0
    }
    if ($found.Count -gt 1) {
        Say "      找到 $($found.Count) 個 allowAllBrowserActions，情況不單純，姐姐不亂改。" Red
        Say '      請把這個訊息回報給姐姐。' Red
        exit 1
    }

    $current = $found[0].Groups[1].Value
    Say "      目前是：allowAllBrowserActions = $current" Gray

    if ($current -eq 'false') {
        Say '      [OK] 已經是 false 了，不用再改。' Green
        Say ''
        Say '  （如果之前改過又變回 true，代表 App 把它蓋回去了，回報姐姐。）' DarkGray
        exit 0
    }

    # ---- 4. 備份 + 改 --------------------------------------------
    Say '[4/5] 備份並修改...'
    $stamp  = Get-Date -Format 'yyyyMMdd-HHmmss'
    $backup = "$cfg.bak-$stamp"
    [IO.File]::WriteAllBytes($backup, $origBytes)
    Say "      [OK] 已備份到：$backup" Green

    # 注意：靜態的 [regex]::Replace(input, pattern, replacement, N) 第四個參數
    # 是 RegexOptions 不是「替換幾次」。要限制次數必須用 instance 版本。
    $rx = New-Object -TypeName System.Text.RegularExpressions.Regex -ArgumentList $pattern
    $newText = $rx.Replace($text, '"allowAllBrowserActions": false', 1)

    # 改完先驗證還是合法 JSON，不合法就不寫
    try {
        $null = $newText | ConvertFrom-Json
    } catch {
        Say '      [X] 改完之後 JSON 格式壞了，已放棄，原檔沒動。' Red
        exit 1
    }

    $enc = New-Object -TypeName System.Text.UTF8Encoding -ArgumentList $hasBom
    [IO.File]::WriteAllText($cfg, $newText, $enc)
    Say '      [OK] 已寫入' Green

    # ---- 5. 回頭驗證 ---------------------------------------------
    Say '[5/5] 回頭驗證...'
    $dummy = $false
    $verify = Read-CfgText $cfg ([ref]$dummy)
    $after  = [regex]::Match($verify, $pattern)

    if ($after.Success -and $after.Groups[1].Value -eq 'false') {
        Say '      [OK] 確認：allowAllBrowserActions = false' Green
        Say ''
        Say '==========================================' Green
        Say '  改好了！現在可以重新打開 Claude 桌面版。'  Green
        Say '==========================================' Green
        Say ''
        Say '  之後 Claude 要開網頁會先問過妳，不會自己亂開。' Gray
        Say '  要還原的話，把備份檔改回原名即可：' DarkGray
        Say "  $backup" DarkGray
    } else {
        Say '      [X] 驗證失敗，請回報姐姐。備份檔在：' Red
        Say "      $backup" Red
        $exitCode = 1
    }
}
catch {
    Say ''
    Say '  [X] 出乎意料的錯誤，設定檔沒有被改壞（有備份的話在同資料夾）：' Red
    Say "      $($_.Exception.Message)" Red
    Say "      位置：$($_.InvocationInfo.PositionMessage)" DarkGray
    $exitCode = 1
}
finally {
    Say ''
    try { Read-Host '按 Enter 關閉' | Out-Null } catch {}
}

exit $exitCode
