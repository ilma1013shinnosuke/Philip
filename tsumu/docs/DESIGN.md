# つむ（Tsumu）汎用ローカル開発支援アプリ設計書

## 1. 目的と設計原則

つむは、AI に渡す前にローカルで「探索→絞り込み→要約」を行う独立
アプリケーションである。一次データを AI へ繰り返し送らず、通常応答は短い
JSON、詳細は `search` と `inspect` で段階取得する。

原則:

1. 登録リポジトリは read-only。状態・索引・レポートはつむのデータ領域
   にのみ保存する。
2. 索引は `staging` snapshotへ構築し、完成時だけcurrent pointerを原子的に切り替える。
   公開済みsnapshotは変更せず、通常テキスト本文はcontent hash単位で重複排除する。
   完成manifestがcurrent published snapshotと同一ならstagingを公開せず、既存IDを
   再利用する。競合・失敗snapshotは再利用対象にしない。
3. ファイルは相対パス、安定path ID、サイズ、mtime(ns)、SHA-256 で識別する。
   前回snapshotから未変更の解析結果とcontent blobを再利用する。
4. 応答は件数、分類、相対パス、行範囲を優先し、本文は短い redacted snippet
   のみにする。
5. `.env`、鍵、証明書、DB、raw data は本文を読まない。秘密候補は値を返さず、
   種別と位置だけを返す。
6. 既存ファイル変更、Git、対象DB変更、外部API、実機操作、削除・認証・設定変更は
   実行しない。品質コマンドは明示承認後も隔離コピーとnetwork拒否sandbox内だけで行う。

## 2. コンポーネント

```text
Codex / Human
      |
      v
Tsumu CLI (JSON / human)
      |
      v
Core ── Registry / Policy / Metrics
  |        |             |
Indexer  SQLite       Runner(approval gate)
  |        |
Context Pack / Search / Reports
  |
Plugins: HomeCore | Stocks
```

- Core: プロジェクト登録、分類、差分、検索、権限判定。
- Task Coordinator: 複数タスクの受付、優先度、並列実行、キャンセル、進捗、
  project lock、resource budget を管理する。
- SQLite: immutable snapshot、content blob、task DAG、pack、memory、recipe、metric。
  登録先には作成しない。
- CLI: 安定した機械向け JSON schema を提供。
- Local API: localhost限定HTTPでread-only commandと並列task APIを公開する。
- Desktop UI: API の承認要求、状態、メトリクスを表示する。MVP 後に実装。
- Plugin: 共通索引を消費し、分野固有の検査だけを追加する。

## 3. 並列タスク実行

つむは、複数の調査・索引・検査・レポート生成を同時に処理できる Task
Coordinator を中核機能として持つ。Codex、Local API、Desktop UIのどこから
依頼しても、同じtask queueと安全規則を使用する。

### 3.1 Taskモデル

各タスクは次の短い構造を持つ。

```json
{
  "task_id": "opaque-id",
  "project": "homecore",
  "kind": "context.build",
  "state": "queued|running|waiting_approval|partial|succeeded|failed|cancelled|stale|superseded",
  "priority": 50,
  "snapshot": 42,
  "risk": "read|local_generation|write|external",
  "progress": {"current": 12, "total": 80},
  "depends_on": [],
  "created_at": "...",
  "started_at": null,
  "finished_at": null,
  "result_ref": null
}
```

結果本体はtask一覧へ埋め込まず、つむ領域のresult cacheへ保存する。
一覧・進捗は短いJSONだけを返し、`task result <id>` で必要な詳細を段階取得する。

予定するCLI:

```text
tsumu task submit --project homecore -- context build --project homecore --query "adapter timeout"
tsumu task submit --project homecore -- security scan --project homecore
tsumu task list --state running --json
tsumu task status <task-id> --json
tsumu task result <task-id> --json
tsumu task cancel <task-id>
tsumu task wait <task-id> --timeout 30 --json
```

Local APIは `POST /v1/tasks`、`GET /v1/tasks/{id}`、
`GET /v1/tasks/{id}/result` を提供し、Desktop UIは同じAPIを利用する。

### 3.2 並列化規則

- 異なるprojectのread-onlyタスクは並列実行できる。
- 同じprojectでも、固定snapshotを読む `search`、`inspect`、report、Plugin検査は
  並列実行できる。
- 同じprojectの索引更新は一度に1件だけ実行する。後続要求は同じ実行へ合流し、
  重複スキャンを行わない（single-flight）。
- 索引更新中も、既に確定した直前snapshotへのread-onlyアクセスを許可する。
- task開始時にsnapshot番号を固定し、1つの結果へ異なる時点のデータを混在させない。
- 将来の既存ファイル変更、Git、DB変更、外部API、実機操作はprojectまたは
  capability単位の排他lockを取得し、並列実行しない。
- 承認待ちタスクはworkerを占有しない。承認にはtask ID、対象、digest、有効期限を
  含め、別タスクへ流用できない。

### 3.3 Workerと資源制御

- 上限は `min(4, logical_cpu_count)` とし、CPU負荷とバッテリー残量で動的に下げる。
- hashing、静的解析、ログ集計などCPU負荷の高い処理はprocess worker、SQLiteや
  小さなreportはthread workerへ分離する。
- projectごと、task種別ごとにCPU時間、メモリ、出力bytes、ファイル数、実行時間の
  budgetを持つ。超過時は短い `budget_exceeded` を返す。
- 優先度付きFIFOとし、小さい対話タスクを長いバックグラウンド索引より優先できる。
- 同一cache keyの要求は1タスクへ統合し、各依頼者へ同じresult refを返す。
- graceful shutdownでは新規受付を止め、read-onlyタスクを完了またはcheckpointし、
  実行中状態を次回起動時に `interrupted` として復旧する。

### 3.4 SQLite整合性

- task、task_dependency、task_event、task_result、project_lockを追加する。
- task状態遷移はtransaction内でcompare-and-setし、二重実行を防ぐ。
- project索引更新は `BEGIN IMMEDIATE` とproject lockを併用する。
- task resultは内容hash、生成元snapshot、schema version、期限を持つ。
- eventとresultには保持期限を設け、日次集約後に安全な削除候補として提示する。
- Desktop UIやAPIへの通知はevent sequence/cursorで差分取得し、全履歴を毎回返さない。

### 3.5 失敗・キャンセル

- 1タスクの失敗は他の独立タスクを停止しない。
- dependencyが失敗した場合、後続は `blocked_by_dependency` とする。
- cancelは協調的に行い、現在の安全なcheckpointで停止する。
- SQLite transaction、Git操作、将来の機器操作の途中では強制cancelせず、
  commit/rollbackまたは結果確認後に停止する。
- retryはidempotentなread-only処理だけを既定許可し、指数backoffと上限を持つ。
- ログは重複署名ごとに分類・集計し、task IDを付けるが秘密値は保存しない。

## 4. Context Pack

`context build` はquestionと固定snapshotから、byte budget内で関連根拠を選ぶ。
出力には `pack_id`、`base_pack_id`、question、snapshot manifest、結論候補、安定path参照、
行番号、関連度、選定理由、不確実性、次候補、候補/選択/送信bytes、token estimatorを含む。
`context changed` は前回 snapshot 以降の added/modified/deleted のみを返す。

rankerはpath、見出し、symbol、本文を別々に評価し、完全一致、複数語一致、正式設計、
Adapter実装、対応テスト、一般参照の順を基本とする。import-onlyは主要根拠から降格し、
質問がテストを求めない場合はテスト根拠に上限を設ける。Context Packは文書・実装・
テストを可能な範囲で分散し、score、正規化relevance、構造化reasonを返す。

byte budgetをhard limitとし、token estimatorは交換可能な測定器として扱う。
既定fallbackは次の近似値である。

```text
avoided_bytes = unchanged_file_bytes
estimated_tokens_saved = avoided_bytes / 4
cache_hit_rate = reused_files / scanned_files
```

厳密な tokenizer 依存を避け、比較可能な同一基準として記録する。

### 4.1 Session Context Ledger

Codexの継続タスクは任意の`session_id`を持てる。つむは
`path_id + line range + content hash`を送信済み根拠としてSQLiteへ保存し、同じ
根拠本文を再送しない。sessionの直前Packを自動的に`base_pack_id`として使用し、
明示baseがある場合はそちらを優先する。台帳digest、snapshot、query、解決済みbudgetを
cache keyへ含め、異なるsession状態の結果を混同しない。

session台帳はつむ領域だけにあり、repositoryやAI外部サービスへ書き込まない。
秘密分類されたファイルは従来どおり台帳・Packのどちらにも本文を保存しない。

### 4.2 Adaptive Budget

任意の`--adaptive-budget`では、質問語数と横断語からfocused 2.4KB、multi-term 5KB、
cross-cutting 8KBを選ぶ。ユーザー指定`--max-bytes`は常にhard ceilingである。
結果にはmode、選定理由、要求上限、実際の上限を含め、再現性のため解決済みbudgetを
cache keyへ含める。

## 5. 分類

- secret: `.env*`, key/certificate/credential 名。内容を索引しない。
- database: sqlite/db/parquet 等。内容を索引しない。
- raw/cache/generated: 規定ディレクトリと拡張子で分類。
- source/document/config/test: テキストのみ記号・行情報を抽出。
- large: 10 MiB 以上（設定で変更予定）。

Git 管理状態は `git ls-files` と `git status --porcelain` から取得し、tracked /
untracked / ignored を区別する。Git がない場所でも動作する。

## 6. 安全と承認

| 段階 | 既定 | MVP |
|---|---|---|
| 読み取り | 許可 | 実装 |
| つむ領域への生成 | 許可 | 実装 |
| 対象repoのコードを実行する検査 | 拒否 | 明示承認後、隔離コピー+sandbox |
| 既存ファイル変更 | 拒否 | 未実装 |
| commit / push | 拒否 | review のみ |
| DB変更 | 拒否 | report のみ |
| 外部API / 実機 | 拒否 | 未実装 |
| 削除 / 認証 / 設定変更 | 拒否 | 未実装 |

将来の承認オブジェクトは `action_id, risk, targets, impact, rollback,
expires_at, digest` を持ち、UI で署名された一回限り token を発行する。

並列実行によって権限が拡張されることはない。各taskは個別のrisk判定と承認を持ち、
高危険度taskを複数まとめて一括承認する機能は提供しない。

## 7. Plugin

HomeCore は四層（収集、蓄積、判断、実行）、reader/executor 分離、Adapter、
timeout/retry/quality/result confirmation、収集停止・鮮度を静的に検査する。
境界判定は本番sourceだけを基準とし、tests、build、cache、生成物を違反から除外する。
テスト・文書の混在言及は別分類の根拠とし、本番情報が不足する場合は `unknown` を返す。
実機・LAN・launchd は read-only 情報取得だけを別 capability として追加する。

秘密検査は値を一切返さず、`critical`（実値らしい秘密・鍵）、`warning`（危険な代入）、
`info`（識別子・環境変数名・template）へ分類する。安全placeholderは限定規則で除外し、
criticalがある場合だけ全体を失敗とする。

Stocks は instrument/dataset/provider/as-of/quality、raw/normalized/indicator/
prediction の分離を確認する。バックテスト実行器は look-ahead、survivorship bias、
fee/slippage/tax、data/code/config version を必須 manifest とし、実売買 capability
とはプロセス・権限・設定を分離する。オフラインSMA backtestは次bar約定、fee、
slippage、tax、dataset hash、config/engine versionを保存し、実売買経路を持たない。

## 8. 移植性とロードマップ

Python 標準ライブラリと pathlib を中心にし、macOS 固有処理は adapter に隔離する。
実装済みの核は、不変snapshot → snapshot固定search/inspect → 根拠付きContext Pack
→ 差分Pack/cache → Task DAG → ローカル解析 → Plugin → Local APIの順で依存する。
Windows/Linux ではデータ領域、隔離Runner、resource監視adapterを交換する。
