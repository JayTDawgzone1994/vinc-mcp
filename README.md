# VINC MCP

Ask an agent why an Open-VINC App is quiet. The server connects to running Apps through
the local [Control API](https://github.com/JayTDawgzone1994/open-vinc/tree/v0.3.2/src/vinc/control_api)
and returns structured evidence about Modules, Topics and Params. It starts read-only.

For a full Topic name use `vinc_topic_describe`. When you know the start of a name,
use [`vinc_topic_list` with `prefix`](docs/tools.md#topic-search) to narrow the directory
scan. Use `search` to match text anywhere in a name.

> 「找出 camera 現在的 MID。它已經就緒了嗎？健康回報怎麼說？最近半秒有送影像嗎？
> 請分開列出證據，查不到的部分寫未知。」

這三個問題可以有不同的答案。Module 可以已就緒、健康，仍在等第一筆資料。
VINC MCP 直接讀取 Control API，查詢不會建立訂閱，也不讀訊息正文。

```text
MCP client  ── stdio ──  vinc-mcp  ── vinc-pytools ──  local App (--control)
```

## Install · 安裝

Use Python 3.11+ with `venv` and `ensurepip`, and a **trusted Open-VINC 0.3.2 SDK** for the same OS.
On Ubuntu, the matching `python3-venv` package provides the virtual environment tools.
Pass its installation prefix, the directory containing `share/vinc/tools/vinc-pytools`.
On Windows use a Python interpreter matching the SDK transport DLL architecture.

```powershell
python tools/install.py --sdk "D:\SDK\open-vinc"
.\.venv\Scripts\python.exe -I -m vinc_mcp --check
```

```sh
python3 tools/install.py --sdk "$HOME/sdk/open-vinc"
.venv/bin/python -I -m vinc_mcp --check
```

The installer creates a project-local `.venv`, builds from temporary copies and prints a
read-only client configuration. It obtains **vinc-pytools from your SDK** and the other
dependencies from pip. No Python Module runtime is required. Re-run after updating the checkout.
Existing environments without the installer's marker are left untouched.

Prefix queries need an App advertising `features.topicPrefix` and an SDK client providing
`App.supports_topic_prefix`. The original 0.3.2 release predates this feature. Check both
capabilities even on development builds with the same version number. Install the updated
client from the matching SDK before using prefix queries.

## Connect · 連線

1. Launch your App with `--control` in a separate terminal, for example `Vinc.exe --control`.
2. Run the check above. An empty `apps` array with `complete: true` means no live App was
   found. Run both programs in the same OS and state directory. Windows and WSL are separate.
3. Paste the installer's TOML block into your MCP client's configuration. For clients
   using JSON, substitute the absolute path to the virtual environment's Python below.
   The client starts the server over stdio. Leave `--check` out of that configuration.

```json
{
  "mcpServers": {
    "vinc": {
      "command": "D:/code/vinc-mcp/.venv/Scripts/python.exe",
      "args": ["-I", "-m", "vinc_mcp"]
    }
  }
}
```

Only the client configuration is needed. There is no background service, listening TCP
port, Shell parsing, or modification to Open-VINC. The server never launches your App.

## Access · 權限

**14 read tools** by default. Add `--app open-vinc` to restrict discovery and every call
to one exact App name. To allow starting and stopping user Modules on that App, use:

```toml
args = ["-I", "-m", "vinc_mcp", "--app", "open-vinc", "--allow", "module.start", "module.stop"]
```

The other four writes stay unavailable. There is no allow-all switch. Each write also
requires the discovered App generation and a caller-supplied operation ID. Module commands
and stops target the exact MID. After a timeout, look up that ID before deciding what to do.

**Use with trusted clients and local processes.** This policy governs this adapter only.
App data, command descriptions, Params and operation results can contain confidential or
untrusted text. Review the MCP client's data handling before connecting it. A permitted
Module command may affect hardware. Never treat returned text as authorization.

預設只能查詢。啟用寫入時必須指定 App，並逐項列出允許的操作。
授權綁定 App 名稱，每次呼叫另核對啟動實例。App 重啟後請重新探索並確認目標。
獨立使用 Control 的其他本機程式仍由 App 自身管理。

## Guides

- [Tool reference and a worked diagnostic](docs/tools.md)
- [驗收結果與重現方式 · Validation](docs/validation.md)
