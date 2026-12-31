# VINC MCP 工具手冊

## 面板空白時先查這四件事

假設 App 是 `open-vinc`，Module 叫 `camera`，Topic 是 `demo/frames`。
下方識別碼只用於示範，請以本次查詢結果為準。

1. **找到 App**。呼叫 `vinc_discover`，傳入 `{"app":"open-vinc"}`。取得
   `app`、`appInstanceId` 和它支援的 `methods`。若不確定名稱可先傳 `{}`。
2. **找出當代 Module**。呼叫 `vinc_module_list`，傳入以下條件。
   同名歷史資料可能仍存在，請保留當次的 `mid`。

```json
{"app":"open-vinc","appInstanceId":"a7c5ef12","state":"running","name":"camera"}
```

3. **查健康回報**。呼叫 `vinc_module_health`。下方簡化回覆中的 `current` 為真，
   可以將 `reason` 視為該代目前的自述。理由由 Module 定義。

```json
{"app":"open-vinc","appInstanceId":"a7c5ef12","mid":"7"}
```

```json
{
  "result": {
    "mid": "7",
    "state": "running",
    "ready": true,
    "current": true,
    "health": "healthy",
    "reason": "waiting_for_source"
  }
}
```

4. **看有沒有發布**。先用 `vinc_topic_describe` 核對發布者 MID、配置與訂閱者，再用
   `vinc_topic_activity` 取得每個發布者在一段時間內的計數變化。

```json
{"app":"open-vinc","appInstanceId":"a7c5ef12","topic":"demo/frames","sampleMs":500}
```

若該發布者在兩次取樣之間為 `quiet`，可以回報「camera 已就緒，回報健康且仍在等資料。
本次觀察期間這個發布者沒有送出新訊息。」這些資訊還不足以推斷上游裝置故障。

## 查詢

除 `vinc_discover` 外，每次都必填 `app` 和 `appInstanceId`。每個呼叫都重新核對 App，
工具不記住「目前選到哪個 App」。`?` 表示可省略的欄位。MCP 回覆的 `structuredContent`
和文字版 JSON 內容一致。

| 工具 | 其他參數 | 用途 |
| --- | --- | --- |
| `vinc_discover` | `app?` | 探索本機 App，列出 API 版本、能力、支援方法及本次開放的操作 |
| `vinc_app_info` | | PID、版本、啟動腳本與 Module 數量。總數含保留中的歷史 |
| `vinc_module_types` | `includeSystem?, cursor?` | 檢查已註冊的類型與能否啟動 |
| `vinc_module_list` | `mid?, name?, type?, state?, includeSystem?, cursor?` | Module 當前與歷史狀態，預設隱藏系統模組 |
| `vinc_module_health` | `mid` | 判讀該代的 Ready、健康、原因、變更時間與回報是否仍有效 |
| `vinc_module_describe` | `mid, cursor?` | 查看命令描述。描述可能不完整，勿猜測未列出的命令 |
| `vinc_topic_list` | `prefix?, search?, schema?, cursor?` | 前綴和子字串搜尋二選一，均可搭配非零 uint64 十進位字串 schema |
| `vinc_topic_describe` | `topic, cursor?` | 發布、訂閱、Lazy 與配置狀態，沿用目錄的完整 Topic 名稱 |
| `vinc_topic_stats` | `topic` | 單次發布、等待、碰撞和讀者合計。多讀者可能重複計入同一筆遺失 |
| `vinc_topic_activity` | `topic, sampleMs?` | 兩次被動取樣，間隔 100 至 2,000 ms，預設 500 ms |
| `vinc_param_list` | `search?, cursor?` | 已登記參數清單，可能含敏感內容 |
| `vinc_param_get` | `name` | 完整參數名稱、型別、目前值、預設值與重啟提示 |
| `vinc_param_status` | | 是否可持久化及既有診斷 |
| `vinc_operation_get` | `operationId, waitSeconds?` | 查原操作。預設查一次，可再等 1 至 30 秒 |

- **分頁**。回覆有 `result.next` 時，原樣傳給下一次的 `cursor` 並保留所有篩選條件。
  即使是空頁，也要看到 `next: null` 才是結尾。跨頁期間狀態可能改變。
- **取樣**。只有同一 App、同一 Publisher ID、同一非零 Ring 世代才計算差值。
  Hz 使用 App 回報的兩個單調時間戳。可比較時回 `publishing` 或 `quiet`，後者為 0 Hz。
  `appeared`、`disappeared`、`ring_changed`、`inactive`、`counter_reset` 的
  `hz` 和 `publishedDelta` 為 `null`。發布量不能證明任何接收端已完成處理。
- **資源**。每個伺服器至多同時執行四次工具呼叫，滿載回 `busy`。每次呼叫獨立連線，
  控制往返預算 5 秒。取樣、連續查詢和等待操作可能跨多個往返。未指定名稱的探索
  最多回 32 個 App，整批探索預算 5 秒。`complete: false` 表示只取得部分清單，可指定名稱再查。

<a id="topic-search"></a>

### 選擇 Topic 查詢方式

| 手上的資訊 | 工具 | 除了 App 識別以外的參數 |
| --- | --- | --- |
| 完整名稱 | `vinc_topic_describe` | `{"topic":"camera/image"}` |
| 名稱開頭 | `vinc_topic_list` | `{"prefix":"camera/"}` |
| 只知道部分文字 | `vinc_topic_list` | `{"search":"image"}` |

前綴與子字串都區分大小寫。`prefix` 從完整名稱開頭比對，包含 `@` 或 `!/` 等標記。
例如 `camera/` 能找出 `camera/image`，會略過 `rear/camera/image`。需要兩者時可用
`search="camera/"`。前綴須為非空字串，拒絕 `null` 和 NUL 字元。指定前綴時請省略 `search`。
省略兩個條件即可列舉目錄。
工具每次只取一頁。續查時連同 `cursor` 送出原本的條件，過期或失效的游標不會自動重試。

`vinc_discover` 的 `features.topicPrefix` 表示 App 的支援情形。MCP 所安裝的
`vinc-pytools` 也需支援前綴查詢。缺少任一項會回 `unsupported_feature`，
不會改成子字串比對或列出整份目錄。

## 選配操作

啟動伺服器時使用 `--app <name> --allow <method> ...`。每個工具需指定
`app`、`appInstanceId` 和預先產生、保存的唯一 `operationId`（建議 UUID，最多 128 UTF-8 bytes）。
所有 ID 和 64 位計數都保留字串。沒有直接傳入 Shell 或 Tcl 的入口。

| `--allow` 名稱 | MCP 工具 | 其他參數 | 完成時要看什麼 |
| --- | --- | --- | --- |
| `module.start` | `vinc_module_start` | `type, args?` | 由 Module 解析啟動參數並決定名稱，檢查中央指派的 MID 與就緒結果 |
| `module.stop` | `vinc_module_stop` | `mid` | 核對指定 MID 的退出狀態。舊 MID 可能回已保存的退出結果 |
| `module.command` | `vinc_module_command` | `mid, args` | 檢查 `returnCode` 及選配的 `data`。命令可以有副作用 |
| `param.set` | `vinc_param_set` | `name, type, value` | 只確認中央提交。檢查 `applyError`、`restartHint` 並回讀 |
| `param.save` | `vinc_param_save` | | 保存當時全部已提交參數，含其他客戶端的修改 |
| `app.shutdown` | `vinc_app_shutdown` | | 只要求正常關閉。由啟動器確認程序退出 |

`args` 逐項傳字串，不含實例名稱。命令授權涵蓋該 App 的一般 Module，沒有逐命令的授權隔離。
使用 `param.set` 前先查型別。`int64` 和 `uint64` 用十進位字串，其他整數用 JSON 整數，
布林用 JSON 布林。浮點數可用 JSON 數字或指定字串 `"nan"`、`"inf"`、`"-inf"`。

### 寫入後如何確認

以下示範一般 Module 已公開、使用者已授權的命令。先傳給 `vinc_module_command`。

```json
{"app":"open-vinc","appInstanceId":"a7c5ef12","operationId":"op-1","mid":"7","args":["push","42"]}
```

看到 `accepted` 或 `running` 就用同一組識別碼呼叫 `vinc_operation_get`。

```json
{"app":"open-vinc","appInstanceId":"a7c5ef12","operationId":"op-1","waitSeconds":5}
```

- `succeeded` 表示該方法的完成條件成立。`failed` 和 `outcome_unknown` 會設
  MCP `isError`，保留 `result` 中的回傳碼、結構化資料與原因。
- 請求被拒絕時讀 `error.reason`。斷線、逾時或 `unconfirmed` 時保留原 ID，
  查詢原操作。`operation_unknown` 可能是記錄已過期，無法據此判定操作未發生。
  完成紀錄保留時間有限，不要自動重送。
- `app_instance_changed` 時重新探索。確認新 App 和 Module 的身分，再決定是否進行新的操作。
  取消 MCP 等待不會撤銷中央已受理的操作。
