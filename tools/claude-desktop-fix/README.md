# 修好 Claude 桌面版的瀏覽器設定

把 `%APPDATA%\Claude\claude_desktop_config.json` 裡的
`"allowAllBrowserActions": true` 改成 `false`，改之前會自動備份。

## 用法

1. **兩個檔案要放在同一個資料夾**（例如都丟到桌面）。
2. 完全關掉 Claude 桌面版（工作列圖示右鍵 → 結束）。
3. 雙擊 `fix-claude-browser.bat`。

沒關 Claude 也沒關係，腳本會停在那裡等你關，關好後它會自己繼續跑。

## 為什麼舊版跑不起來

| 問題 | 後果 |
|---|---|
| 兩個檔都是 LF（Unix）換行 | cmd.exe 需要 CRLF。LF-only 會讓 `if not exist ... (` 的多行括號區塊解析錯亂 |
| `.bat` 內含中文，但存成 UTF-8 無 BOM | cmd 用 OEM 碼頁（cp950）讀 `.bat` 的位元組，中文路徑變亂碼 → 永遠找不到 `.ps1` |
| `.bat` 寫死中文檔名 `修好設定.ps1` | 檔案下載後被改名（例如 `____.ps1`）就對不上 |

## 這版怎麼避免再壞

- `.bat` **全 ASCII、CRLF**，完全不含中文（中文只留在 `.ps1` 裡）。
- `.bat` 找不到 `fix-claude-browser.ps1` 時，會自動抓同資料夾裡的**任何一個** `.ps1`，所以檔名被改掉也還是能跑。
- `.ps1` 存成 **UTF-8 with BOM**，Windows PowerShell 5.1 才讀得懂中文。
- `.gitattributes` 鎖住換行與編碼，避免之後 commit 又被 git 正規化壞掉。

## 安全設計

- 動手前先確認原檔是合法 JSON，壞檔不碰。
- 改之前備份成 `claude_desktop_config.json.bak-<時間戳>`。
- 改完先驗證新內容仍是合法 JSON，不合法就放棄寫入。
- 寫入後回頭重讀驗證。
- 找到 0 個或 2 個以上 `allowAllBrowserActions` 都不動手，直接回報。

**編輯這兩個檔的時候請保持上述換行/編碼規則，否則會再壞一次。**
