# Philip（旧Tsumu）汎用ローカル開発支援アプリ設計書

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

共通実行規則は全体AGENTSと開発室POLICYを正本とする。Philip固有の詳細運用は
[docs/OPERATIONS.md](OPERATIONS.md)をlegacy-referenceとして参照する。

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

現在利用できる主なCLI:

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

`git review`はread-onlyを維持したまま、branch、upstream、ahead/behind、作業tree、
未送信commit内の秘密候補と大容量fileを確認する。remoteは更新せず、判定範囲を
`local_tracking_ref_only`として明示する。未設定upstream、behind、dirty tree、
秘密・大容量file、検査失敗、未送信commitなしはblock理由として構造化する。
Git commandの失敗やtimeoutを空結果と同一視せず、push候補判定は必ず安全側へ倒す。
このreportはcommit、push、fetchを実行せず、人間による確認と外部操作承認を置換しない。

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
既存state保存先の決定は`platform_paths`へ分離し、macOSの
`Application Support/Tsumu`とXDGの`tsumu`を互換契約として明示的に維持する。
実装済みの核は、不変snapshot → snapshot固定search/inspect → 根拠付きContext Pack
→ 差分Pack/cache → Task DAG → ローカル解析 → Plugin → Local APIの順で依存する。
Windows/Linux ではデータ領域、隔離Runner、resource監視adapterを交換する。

## 9. v0.4 境界と互換性

v0.4はv0.3への加算である。CLI、Local API、Context Packは
`schema_version: 1.1`と`schema_compatibility: [1.0]`を返し、既存fieldを残す。
新tableは追加せず、測定eventと比較実験は既存`runs.summary_json`へ保存する。

Context Packは`evidence_coverage`、`contradiction_detected`、`stale_snapshot`、
`omitted_relevant_candidates`、escalation情報、次query、budget拡張提案を持つ。
矛盾を証明できない場合は`unknown`、根拠不足時の結論は非断定とする。鮮度検査は
Pack内の安全な索引fileだけをmetadata/hashで比較し、secret、DB、Rawを開かない。
cached Packも返却時に再検査する。budget拡張は設計、repository横断、本番、
security、根拠不足・矛盾、test失敗、危険操作、関連file変更にだけ提案する。

`route recommend`は決定的ruleでAIを実行しない。層境界、security、Git履歴、DB、
削除、外部service、実機、根拠不足、複数Agent統合はfrontier modelと最終reviewを
推奨する。`plan action`は対象・影響・rollback・検証・期限・digestを返すだけで、
承認と実行はCodexと人間に残す。

Task Coordinatorのstateはlocal index/search/context/inspect/check/reportだけを表す。
Codex会話、Agent、model stateは保存・起動しない。品質testは従来どおりCLIで
明示承認された隔離processに限定し、Coordinator/APIから承認flagを渡せない。

## 10. v0.4 測定schema

`context_pack_count`, `actual_followup_retrieval_count`, `cache_hit_count`,
`evidence_suppressed_count`, `candidate_bytes`, `selected_bytes`,
`transmitted_bytes`, `context_reduction_rate`, `cold_or_warm`を区別する。
旧`additional_retrievals`は互換fieldだが実測followupと同値であり、過去eventから
復元不能な値は`null`とする。

比較実験は`without_tsumu`, `tsumu_v03`, `tsumu_v04`をrouteとして、task class、
cold/warm、model/reasoning、実測input/output token、推定token、Pack bytes、
request/followup、elapsed、test/acceptance、rework、最終指摘、qualityを保存する。
AI利用量を取得できない場合は`null`とし、推定tokenと実測tokenを混同しない。

## 11. v1.0 Evidence Compiler

v1.0の中心は検索結果の圧縮ではなく、immutable snapshotから検証可能なFactを
コンパイルすることである。

```text
Repository snapshot
  -> deterministic Fact Graph
  -> Task Contract
  -> coverage + counter-evidence pass
  -> Proof Bundle
  -> compact Task Capsule
  -> on-demand Evidence expansion
```

Fact IDはsnapshot、path ID、行範囲、content hashから決定的に生成する。対応する
handleだけをPhilip領域へ保存し、原文は既存snapshot blobを参照する。secret、DB、
Raw、binaryはFact対象外である。Fact GraphとProof Bundleのtableは派生cacheであり、
削除されても対象repositoryに触れず再構築できる。

Task Contractは目的、acceptance criteria、必要なevidence classを持つ。Proof Bundleは
claim、支持Fact、反証候補、Coverage Matrix、stale、未解決事項を返す。必要classが
欠ける場合は断定せず`partial`または`insufficient`とする。反証候補がない場合も
counter searchを実施済みであることと、未実施であることを区別する。
architecture、security、本番、Git履歴、DB、削除、外部API、実機は独立したrisk
gateで判定し、coverageがcompleteでも圧縮緩和とfrontier reviewを要求する。

Local Answer Gateは定義場所、symbol、import、件数、変更fileなどsnapshotから
決定できる事実照会だけを完結可能とする。設計、architecture、security判断、
複数根拠の意味統合はCodexへ残す。Structural Deltaはfile全文ではなくsymbolの追加・
削除とcontent hash変化を返し、Verification Deltaは前回検査から増減した失敗だけを
返す。

CLIの正式入口は`philip`である。`tsumu`、`workbench`、旧DB保存場所、既存JSON fieldは
移行期間中の互換入口として維持する。製品表示と技術schemaを分け、JSON fieldには
執事風の比喩語を使用しない。

## 12. v1.0.1 False-sufficient防止

routeとProofは一つの決定的risk分類器を共有する。日本語の「設計する」、判断基準、
評価基準、方針変更、層境界をarchitecture riskとして扱う。高リスクタスクでは
構造上のcoverageがcompleteでも最終的な`evidence_coverage`を安全側へ落とし、
frontier reviewなしにquality gateを通さない。

`structural_evidence_coverage`は必要な分類の存在、`substantive_evidence_verified`は
選択箇所の関連度と設計影響確認、`decision_readiness`はCodexが判断を開始できるかを
表す。設計タスクではsource Factから依存graphを辿った`impact_scope`がcompleteで
なければ未解決とする。反証候補は負の語が実際の周辺行にあるものだけを最大2件返し、
値をredactした短いexcerptと理由を付ける。

Proof policy versionはbundle IDへ含める。旧policyの保存済みBundleはそのまま信用せず、
`proof_rebuild_required`、`partial`、frontier reviewとして返す。

## 13. v1.1 Shared Evidence

v1.1はAI、Agent、IDEを実行・複製せず、同じEvidenceを複数の受取先で再利用する。
Proof BundleのJSONを中立形式とし、専用のCodex/Cursor変換は持たない。

Delta Bundleは`base_bundle_id`とcurrent Bundleを比較する。task contract、
Proof policy、Fact budgetが一致しない、またはbaseを取得できない場合はfull Bundleへ
フォールバックする。未変更判定にはproject境界内のpath ID、行範囲、content hash、
Evidence classの完全一致を要求する。mtime、検索順位、Fact IDだけでは抑止しない。

```text
same identity proven -> suppress and count
content changed       -> updated fact
identity uncertain    -> added + removed
base unavailable      -> full bundle
contract/policy/budget mismatch -> full bundle
```

Fact差分とは別にcoverage、stale、frontier review、decision readiness、unresolved、
quality gate、impact scopeの変化を`quality_changes`へ含める。削除済みFact IDも必ず
通知し、過去のEvidenceが残り続けることを防ぐ。Delta利用者はbase Bundleを取得済みで
なければならず、baseの有無を確認できない受取先はfull Bundleを使う。
`transmitted_bytes`は`metrics` objectを除いたcanonical compact JSONのUTF-8 bytesと
定義し、自己参照する測定fieldによる値の揺れを避ける。

Safe ExpandはProofに選択されたFactだけを対象とする。summaryは既定800 bytes、
detailは既定8KB、hard limitは16KBで、どちらも共通redaction経路を通す。Handoffは
snapshot、coverage、stale、frontier review、未解決事項と、Bundle取得前に判断しない
指示だけを返し、会話全文やAI状態を保存しない。

品質の原則は、同一性を証明できる場合だけ省略することである。false sufficient、
stale見逃し、secret露出、別project混入、変更Fact抑止のいずれかがあれば、削減率に
かかわらずリリースを停止する。

## 14. v1.3 “Hermes”

Hermesはv2の安定Evidence Protocolへ向けた互換的な中間層である。AI、Agent、
エディタを実行せず、受取先が確認済みのEvidenceだけを再利用する。

### 14.1 SnapshotViewと複合検索

1つのlocal operationは、固定snapshotのmetadata、安全なcontent blob、path lookupを
`SnapshotView`として一度だけ取得する。通常検索とcounter searchを1回のfile走査で
採点し、Proof作成中にSQLite接続、BLOB decode、path map構築を繰り返さない。
SnapshotViewはprocess内cacheであり、公開snapshotやDBを変更しない。

初回索引は、変更候補を列挙・分類してからworkloadとMacの空き資源を評価する。
小規模処理は直列のままとし、64MB以上かつ平均file sizeが256KB以上の場合だけ、
AC接続かつ低負荷なら最大6 threadで安定読込とSHA-256計算を行う。battery運用、
高負荷では1〜3 workerへ縮退する。秘密、DB、Rawのcontentはworkerへ渡さず、
SQLite staging、manifest生成、single-flight判定、atomic publishは直列である。
結果にはworker数、選定理由、列挙時間、解析時間をmetricsとして残す。

### 14.2 Delivery Ledger

prepared deliveryは`delivery_id`、project、opaque receiver ID、Proof Bundle、
snapshot、profile、input digest、期限を持つ。Evidenceが受領済みと見なされるのは、
receiverとdelivery IDが一致する明示acknowledgement後だけである。

```text
prepared + not acknowledged -> same full delivery
acknowledged exact identity  -> reference
acknowledged changed body    -> verified exact patch or full
expired                      -> cannot seed receiver ledger
receiver mismatch            -> reject
base unavailable             -> force-full
```

PhilipはCodexの会話、Agent状態、model状態を保存しない。receiver ledgerに保存するのは
redact済みEvidence、hash、path ID、行範囲、Evidence class、受領deliveryだけである。
登録repositoryには書き込まない。

### 14.3 Evidence Fragmentとexact patch

Hermesのfragment identityはpath ID、Evidence class、redacted body hash、file content
hashから作る。同じ本文でもfile envelopeが変わった場合は未変更referenceにしない。
v2で依存関係付きsemantic fragmentが証明されるまでは、file hashを安全境界として残す。

patchはline index、delete count、insert linesからなる可逆操作である。送信前にbaseへ
適用してcurrent本文と完全一致すること、結果body hashが一致すること、patch JSONが
full fragmentの60%未満であることをすべて確認する。1条件でも失敗すればfullを返す。

品質summaryもcanonical JSON hashが一致し、base deliveryがacknowledgedの場合だけ
参照化する。受取側がbaseを取得できない場合は`--force-full`でEvidenceと品質summaryを
再配送できる。

### 14.4 Profileと品質gate

Evidence本文上限はcompact 800 bytes、standard 1600 bytes、review 4000 bytesである。
Proofの`compression_relaxed`がtrue、またはEvidence展開中にsnapshotがstaleになった
場合、effective profileをreviewへ上げる。staleを最終確認で検出した場合はcoverageを
partial、quality gateをfailed、decision readinessをadditional evidence requiredへ
安全側に変更する。

### 14.5 互換性と非対象

Hermes delivery schemaは2.2で、2.1、2.0、1.1、1.0との互換情報を返す。既存CLI、
Proof Bundle 2.1、Context Pack 1.1、既存DB tableを削除・改名しない。追加tableは
派生local stateであり、v1.1へrollbackしても参照されない。

v1.3ではMCP、VS Code拡張、Cursor固有連携、メニューバーアプリ、複数repository
workspace、AI model起動を実装しない。これらはHermesの測定結果と安全性を確認した後の
別releaseで扱う。

## 15. v1.4 “Thoth”

ThothはHermesのEvidence Deliveryを維持し、測定・改善判断・明示fileのEvidence選択を
追加する。AI、Agent、editorを起動せず、登録repositoryをread-onlyのまま扱う。

### 15.1 明示fileと関連test

Task Contractのtaskまたはacceptance criteriaにproject-relative file名が含まれる場合、
通常の語句scoreより先にimmutable snapshot上の完全pathまたはbasenameを解決する。
取得できない、protected、budget内で選べない場合は`requested_files`と`unresolved`へ
理由を返し、推測で別fileを代用しない。明示したsourceに関連するtestを要求した場合、
任意のtest fileが見つかっただけではtest coverageをcompleteにしない。impact scopeは
明示sourceを起点に計算する。

Task Contractが変更fileまたは差分の確認を求める場合、`snapshot_changes`の追加・変更
fileを優先Evidenceとし、対象数までFact budgetを上限内で拡張する。budget、protected
分類、削除によって取得できない項目は`changed_files`と`unresolved`へ残し、
`changed_paths` coverageをmissingにする。impact scopeは変更されたsourceを起点にする。
risk分類はtaskだけでなくacceptance criteriaも対象とし、IndexedDBとmigrationは
DB変更としてfrontier reviewを要求する。

credential、secret等を名前に含むfileは原則protectedである。ただしMarkdown等で
broker、policy、design、contract、spec、guideと明示された設計文書はdocumentとして
扱い、本文は従来どおり秘密検査とredactionを通す。秘密値らしい内容は返さない。

高影響機器または機器横断検証は決定的risk ruleでcriticalとし、
`frontier_review_required`と`compression_relaxed`をtrueにする。

### 15.2 Savings Measurement Ledger

Savings Ledgerは`prepare` 1 Deliveryにつき1 measurementを持つ。single-flightで同じ
prepared Deliveryを返した場合はprepare attemptとcache hitだけを加算し、Delivery
bytesを重複計上しない。状態は`open`、`acknowledged`、`finished`、`expired`、
`historical`で、確定削減の集計対象は`acknowledged`と`finished`だけである。

```text
prepare -> open measurement
same prepared delivery -> same measurement + attempt/cache count
acknowledge -> confirmed hard measurement
explicit finish -> confirmed + caller-reported actual values
expiry without confirmation -> excluded from confirmed savings
legacy context pack -> historical generated, confirmation unknown
```

測定値は次の3区分を混合しない。

- `hard_measured`: canonical Delivery bytes、ACK、fragment/cache reuse、index run、local
  runtime、prepare-to-close wall time、およびcallerが明示した実token・実時間・往復・
  手戻り・test/criteria。
- `estimated`: `utf8_bytes_divisor/v1`によるtoken推定と、
  `avoided_local_and_delivery_work/v1`による時間range。算出根拠を必ず返す。
- `counterfactual`: 同一Task Contract digestで`without_tsumu`と比較対象の実測routeが
  揃う場合だけ。推定値は比較に入れない。

`savings_measurements`はtask本文、Evidence本文、path、家庭情報、秘密値を保存せず、
task digest、分類、opaque receiver、scalar metrics、由来だけを持つ。
`savings_investments`は利用者が明示した開発時間・費用だけを保存する。未登録時のROIは
`unknown`で、実A/Bがない場合の回収率・損益分岐は推定rangeと明記する。

backfillは`evidence_deliveries`、`context_packs`、`runs`に既に保存された値だけを使う。
Deliveryをbytesの正本、index runをsnapshot reuseの正本として二重計上を避ける。
過去に取得されていないAI token、AI wall time、ACK、test結果を0で埋めない。
Local APIとTask Coordinatorへ公開するのはread-onlyな`savings report`だけであり、
finishとinvestment登録は明示CLIに限定する。

### 15.3 横断改善cycle

`improvement_cycles`はversion、codename、実測development tokens/seconds、各倍率、
通知状態を持つ。release gateは全projectの同一Task Contract A/B実験を合算するが、
比較対象でtestとacceptance criteriaが成功し、比較可能なquality scoreが低下していない
実験だけをverified savingsに数える。tokenと時間の両方が既定2倍へ達した時だけ
`next_minor_update_recommended: true`を返す。estimated savingsは進捗表示に使えても
gateを解除しない。Philipは次版の開発を自動開始しない。

macOS通知はlaunchdが3時間ごとに`cycle status`相当のSQLite集計だけを行う。
repository scan、index、Evidence本文読込、外部通信、AI起動は行わない。初回達成時に
通知し、acknowledgeされない場合は24時間以上空けて再通知する。

### 15.4 互換性

既存project、snapshot、Context Pack、Proof Bundle、Delivery、receiver ledgerを
削除・改名しない。追加tableとindexはPhilipのlocal DBだけに加算する。旧CLI fieldは
維持し、新しいcross-project report、cycle status、requested filesは追加fieldとして
返す。

## 16. v1.5 “Themis”

Themisは、AI利用量の実測、version付き推定、repository全体を再送した場合の参考比較、
品質確認済みA/B実測を別のmeasurement classとして返す。`observed`はlocal bytes・runtime
や明示入力、`estimated`はversion付き推定器、`potential`はrepository再読込相当、
`verified`は同一Task Contractの品質確認済みA/Bだけである。baselineがなければactual
token/time reductionは`null`かつ`unverified`であり、potentialとestimatedはrelease gateを
解除しない。既存の`hard_measured`、`estimated`、`counterfactual` fieldは互換のため残す。

検証係はtask/criteriaから関連testを計画する。関連が証明できない場合、または設計、
security、DB、Git、削除、外部API、実機に関わる場合は全testとfrontier reviewを推奨する。
実行は明示承認後のnetwork拒否disposable copyだけで行い、登録repositoryへ生成物を残さない。
failure summaryはredact済みfingerprint、件数、前回との差分だけを返し、長いログ本文や秘密値を
返さない。

## 17. v2.1 ストレージ保守

`storage inventory`は既存DBをSQLiteのread-only URIと`query_only`で開き、schemaを
作成・移行しない。管理領域の物理容量はsymlinkを辿らず集計し、読取不能またはsymlinkを
検出した場合は不完全な容量を正常値として扱わず停止する。DB、WAL、shared memory、
その他stateを物理分類し、snapshot、content blob、reuse cacheを論理分類する。

削除候補は、30日を超えたreuse summary、期限を超えた未確認delivery、supersededかつ
未参照のsnapshot、全foreign keyを調べて未参照と証明したcontent blobに限定する。
current snapshot、projectごとの直近superseded snapshot、非cascade foreign key、taskと
project memoryから参照中のsnapshotは保護する。snapshot削除後に未参照となったblobは、
同じtransaction内で参照を再計算してから削除する。

明示実行とscheduled実行は、preflight inventory、single-flight file lock、
`BEGIN IMMEDIATE`、前後のquick check、foreign key checkを必須にする。失敗時は全削除と
履歴をrollbackする。1回の削除件数には上限を持ち、残件理由を返す。scheduled実行は
1分loadをCPU数で正規化し、閾値を超える場合は開始しない。AI、repository索引、network、
外部送信、`VACUUM`はこの経路から起動しない。

`storage_maintenance_runs`は直近100回だけを保持し、観測容量、論理回収量、分類別件数を
保存する。repository本文、path、会話、秘密値は保存しない。macOS launchd adapterは
明示install時だけ追加し、24時間間隔、低優先度、起動直後実行なし、出力破棄とする。

## 18. v3.0 anonymous advisory

v3.0は、匿名scalarの観測、決定的route推奨、stdin専用shadow runnerを提供する。
判定は純粋coreへ集約し、runnerはschema検証と結果の包装だけを行う。DB、cache、network、
AI、実runner、既存CLI/APIには接続しない。

入力は完全一致schemaの匿名scalarだけを許可し、task本文、ID、path、秘密、重複key、
NaN・Infinity、上限超過を拒否する。観測は完全schema、集計不変条件、有限値、改変検知を
再確認する。推薦は観測から再計算し、task実行、承認、外部操作を常にfalseで返す。

feature flagは初期OFFであり、v3.0の推薦は常にadvisoryである。将来の自動route選択には、
匿名の通常タスク20件、品質維持、実測token削減30%以上、時間・手戻り・不具合・承認負担の
非悪化、月3時間以内の保守、反復需要、費用回収可能性、人間の有効化判断をすべて要求する。
条件を満たしてもtask実行は許可しない。flagを切れば既存の固定ruleへ戻る。

開発摩擦はstage、reason code、delay、retry、followupだけを最大1000件・線形時間で集計する。
本文、Evidence、path、秘密を受け取らず、DB、repository scan、networkを使わない。
開発室へは`PROJECT_UPDATE`の5項目に合う集計値と改善codeだけを返す。
詳細なTask Contractと承認境界は`V3_READINESS.md`を正本とする。
