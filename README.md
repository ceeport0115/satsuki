# 皐月壓縮管理員 2.0

一款在本機整理壓縮檔和整季字幕的 Windows 工具。建置後雙擊 `../outputs/皐月壓縮管理員.exe`，把檔案拖進視窗即可使用。這個分支提供原始碼、測試與建置工具。詳細操作見 [使用說明](guide.txt)。

| 想做的事 | 操作 |
| --- | --- |
| 解開多包同名字幕 | 拖入多包 ZIP 或 7z，每包各自建立資料夾，已有同名資料夾就另存。也能讀取 RAR、TAR、ISO 與常見分割檔。 |
| 修正舊 ZIP 亂碼 | 按兩下查看清單，切換日文 Shift-JIS 或繁中 Big5，核對檔名後再解開。 |
| 先看看內容 | 可預覽字幕、文字、圖片、PDF 和 DOCX 本文。預覽受檔案大小及格式限制。 |
| 整理整季影片 | 在「字幕配對」加入影片和字幕包，按「分析集數」。確認後把勾選的字幕複製到影片旁，保留原檔。 |
| 選擇壓縮方式 | 在「建立壓縮檔」按「估算大小」，依取樣結果選 ZIP 或 7z。可另設密碼。 |
| 復原解壓縮 | 從最近 60 筆紀錄選擇作業。只會移除原位置上仍與原始指紋相符的輸出檔案。 |

密碼保管和右鍵選單都由使用者主動啟用。密碼以 Windows 使用者帳戶加密，紀錄只留在本機。右鍵選單不更動預設開啟程式。

## 程式與重建

沿用 [Satsuki Extract](https://github.com/ceeport0115/satsuki/blob/6e6c3d0b5026660f333cbfc8f4e93166c1c9d612/extract.py) 的 `extract.py` 命令列入口。壓縮核心在 `engine.py`，字幕配對在 `pairing.py`。Windows 介面為 `app.py` 與 `viewer.py`，使用者設定、密碼及復原在 `localdata.py`。不需要登入或外部 AI。

在 Windows 11 x64 與 Python 3.13 的虛擬環境中，於本目錄依序執行以下指令。第一次準備套件及 [7-Zip 26.06](https://github.com/ip7z/7zip/releases/tag/26.06) 需要網路。`prepare_7zip.py` 會驗證官方檔案的 SHA-256，從安裝包取出 7z.exe、7z.dll 及 License.txt 放入 bin，不執行安裝程式。若已有相符的檔案，會直接沿用。

```powershell
python -m pip install -r requirements.txt
python -B prepare_7zip.py
python -B -X utf8 -m unittest discover -v
python -B -X utf8 app.py --satsuki-self-test
python -B -X utf8 build.py
```

建置程式先在獨立臨時資料夾測試 Windows EXE，通過後才換上正式檔。單元測試 32 項，封裝後自我檢查 26 項。選單測試使用臨時登錄機碼，不會啟用正式選單。測試用 12 個模擬影片檔名和 ZIP 內真正的字幕檔，驗證路徑與複製行為，不測試影音播放或翻譯。復原僅適用圖形介面，不包含命令列。

## 命令列

```powershell
python -B extract.py "第一集.zip" "第二集.zip" -o "字幕"
python -B extract.py "舊檔.zip" --encoding cp932 --nested
```

命令列會為每一包建立獨立資料夾。選用「展開內層」最多往下解三層，並保留內層壓縮檔。請自行確認壓縮檔來源，副檔名提醒無法代替防毒軟體。
