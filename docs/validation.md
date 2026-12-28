# VINC MCP 0.1.0 · 驗收紀錄

測試使用 [Open-VINC v0.3.2](https://github.com/JayTDawgzone1994/open-vinc/tree/868c951d9259b9cdb7ee316a1f868a9230abccc1)
的 Release 範例與同版 `vinc-pytools`。每輪都含一個完整的 stdio 整合案例，
在隔離的狀態目錄中以相同 App 名稱啟動兩代真實程序。表中時間為測試耗時。

| 環境 | Python | MCP SDK | 結果 |
| --- | --- | --- | --- |
| Windows 11 x64 26300，MSVC 19.51 | 3.13.12 | 1.30.0 | 85/85，11.86 秒 |
| 同一 Windows，另載入宣告的最低 MCP SDK 版本 | 3.13.12 | 1.26.0 | 85/85，13.99 秒 |
| WSL2 Ubuntu 24.04.5 x86_64，ext4，GCC 13.3 | 3.12.3 | 1.30.0 | 85/85，5.06 秒 |

三輪均無略過。Windows 和 WSL 的 Ruff 檢查、格式檢查與 pip 相依檢查通過。
Windows 的 MCP 1.30.0 使用安裝後的伺服器與用戶端，測試工具從另一個環境載入。
1.26.0 使用獨立 SDK 目錄與開發環境，其餘相依未降到各自最低版。

## 驗了什麼

- **真實用戶端與 App**。由 Python MCP ClientSession 在 stdio 上發現目標、核對 PID，
  以唯讀模式直接呼叫未開放的寫入並確認中央無此操作。另一個受限於該 App 的連線
  跑完六種操作與所有查詢。確認 Param 儲存、正常關閉、再次啟動及舊 App 識別拒寫。
- **先有健康，再有資料**。範例 Module 從 `healthy / waiting_for_source` 到
  `healthy / source_received`。一次 `push 42` 後計數從 0 到 1。查詢前後端點清單相同。
  以相同名稱重啟 Module，再對舊 MID 送命令及停止，確認新 MID 仍正常且零發布。
- **受控測試**。模擬 64 位計數、跨 Ring、Lazy 閒置、查詢途中斷線、操作結果不確定、
  分頁、識別碼、參數型別和上限。用 MCP 記憶體通道驗證四筆同時占用時，
  第五筆回 `busy` 且沒有交付給 Control，解除後可再查詢。
- **安裝**。使用同版官方用戶端來源、VERSION、LICENSE、NOTICE 和 Windows 實際建置的
  Control DLL，依 SDK 目錄布局組裝測試副本。兩平台各做全新安裝，沒有重跑整包 SDK 安裝。
  Windows 另從空白工作目錄直接套用安裝器輸出的 TOML，發現 14 個唯讀工具。

## 重現

先依 [README](../README.md) 完成安裝並啟用該虛擬環境。以下操作使用測試依賴，
不需修改 App 原始碼或連上既有服務。

```sh
python -m pip install "pytest>=8" "ruff>=0.13"
python -m pip check
python -m ruff check src tests tools
python -m ruff format --check src tests tools
python -m pytest -q
```

預設略過 `test_live_control`。要跑完整測試，設定 `VINC_TEST_EXE` 為受信任、無自訂啟動腳本的
標準 Vinc 部署內執行檔絕對路徑，然後重新執行 `python -m pytest -q`。

```powershell
$env:VINC_TEST_EXE = "D:\example\Vinc\Release\Vinc.exe"
python -m pytest -q
```

```sh
VINC_TEST_EXE=/path/to/Vinc/Release/Vinc python -m pytest -q
```

測試會核對受管清單與檔案摘要，只啟動暫存副本。請保留原部署內的隱藏清單。
需要可在本機建立程序與使用本機通訊的測試環境。

## 首輪狀況與邊界

- Windows 的一次沙箱內 MCP 通道測試沒有輸出進度，手動結束該次測試。
  單獨在原生環境跑 5/5 通過，再完成上表兩輪全量驗收。沙箱停滯原因未確認。
- 測試用 Ubuntu 的系統 Python 缺少 `ensurepip`。已驗證安裝器提前拒絕，
  不留下半套環境。另以補齊 Ubuntu venv 套件的獨立 Python 副本和離線套件庫驗證全新安裝。
- 本輪沒有跑 macOS、Python 3.11、真實 MMDD、4,360 Topic 壓力或特定桌面 AI 客戶端。
  驗證了程式化 MCP ClientSession。沒有啟用公開網路服務，也沒有驗證跨主機操作。
