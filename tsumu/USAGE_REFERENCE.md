> status: reference。通常はREADMEだけを読み、CLI・API・version別機能の詳細が必要な場合だけ本書を参照する。

# Philip（フィリップ）

必要な根拠だけを整える、Macの中のローカル開発執事です。旧称は
つむ（Tsumu）です。Codex に
リポジトリ全体を渡さず、Mac 側で索引・差分・検査を行い、短い JSON だけを
返します。HomeCore や株式解析のリポジトリとは独立して動き、登録先には既定で
書き込みません。

v1.0では、v0.4の索引・Context Pack・session台帳を維持したまま、Fact Graph、
Task Contract、Proof Bundle、Evidence Handle、Task Capsule、意味差分、
Local Answer Gateを追加しました。根拠充足度、
矛盾、snapshot鮮度、budget拡張理由を短い固定schemaで返します。決定的なroute推奨と、
危険操作を実行しない安全計画も追加しました。既存DBとv0.3のfieldは維持されます。

v1.1では、同じProof Bundleの根拠をAIやエディタへ繰り返し送らないため、
保守的なDelta Bundle、Fact単位のbounded expansion、短いhandoffを追加しました。
AIやエディタをPhilipから起動せず、共通JSONをどの受取先でも利用できます。

v1.3 “Hermes”では、v1.2相当の内部最適化を統合し、1つのimmutable snapshotを
検索・反証探索・Evidence展開で共有します。受取先が確認済みのredacted Evidenceだけを
参照化し、変更本文はローカルで完全復元とhash一致を確認できた場合だけexact patchで
配送します。`prepare`は索引、Proof、品質gate、配送形式の選択を1コマンドへまとめます。

v1.4 “Thoth”では、複数projectを横断するSavings Ledgerと、品質を落とさず実測で
回収できたtoken・時間を使う改善cycleを追加します。次のminor updateは、前版の
開発tokenと時間を両方とも2倍回収した場合だけ推奨します。3時間ごとの確認はSQLiteの
短い集計だけで、達成時に初回通知し、未確認なら24時間ごとに再通知します。
また、タスクに明記されたfileを最優先し、未取得file・関連test不足・高影響機器の
横断検証を安全側に明示します。

v1.5 “Themis”では、観測値・推定値・repository比較の参考値・品質確認済みA/B実測を
固定schemaで分離します。関連testの選択計画、network拒否の隔離実行、短い失敗fingerprint
も追加し、Philipは検証の実行結果をAIへ渡す前に圧縮します。

v2.0では、Task Contract、代替調査gate、成功結果の完全一致reuse、一方向handoff、
project競合確認、検証gateを一つのread-only開発制御経路へ統合します。不明、高risk、
既存代替の採否、project競合はAI handoff前に停止し、会話全文、秘密、生ログを
保存しません。配布名、CLI、既存保存先と既存DB schemaの互換性を維持します。

v2.1では、Philip管理領域全体の容量、DB/WAL、snapshot、content blob、reuse cacheを
read-onlyで棚卸しします。期限切れdelivery、30日超のreuse cache、未参照の
superseded snapshotとcontent blobだけを、単一実行・transaction・整合性検査付きで
整理できます。current、直近rollback、Evidence等から参照中のsnapshotは保護します。
定期実行は低負荷時だけ動き、AI、索引、network、`VACUUM`を開始しません。

代表的なv2入口は次のとおりです。いずれもAIや外部処理を自動開始しません。

```bash
philip task contract --task "既存moduleの限定修正" \
  --alternatives-json '[]' --json
philip reuse report --json
philip portfolio summarize --states-json '[]' --json
philip control prepare --task "既存moduleの限定修正" \
  --alternatives-json '[]' --project-states-json '[]' --json
philip storage inventory --json
philip storage maintain --dry-run --json
```

## セットアップ

```bash
cd tsumu
python3 -m venv .venv
.venv/bin/pip install .
export WORKBENCH_HOME="$PWD/.workbench-data"
tsumu project add /absolute/path/to/repository --name homecore --json
```

`WORKBENCH_HOME` を省略した場合、状態は
`~/Library/Application Support/Tsumu` に保存します。`workbench` も互換用の
別名として利用できます。
新しい`philip`コマンドも利用でき、`tsumu`と`workbench`は互換入口として残ります。
データ領域も既存利用者を壊さないため、当面は旧Tsumuの場所を継続利用します。

名称にはPhil Schillerへの敬意を込めていますが、本プロジェクトは本人および
Apple Inc.とは関係なく、承認・提携を受けたものではありません。

### v1.0.1 品質修正

v1.0.1では、`設計する`、判断基準・評価基準・方針・層境界を含むタスクを
決定的に高リスク分類します。設計、security、Git履歴、DB変更、削除、外部API、
実機、本番などは、構造上のFact分類が揃っていても`sufficient`だけで判断せず、
`frontier_review_required: true`と`compression_relaxed: true`を返します。

Proof Bundleは構造上のcoverageと、内容・影響を確認した判断可能性を分離します。
設計タスクでは既定Fact budgetを7から14へ自動拡張し、実装からの影響範囲、
反証候補の短い理由・redacted excerpt、未解決事項を返します。v1.0.0で保存された
Proof Bundleは安全側に`proof_rebuild_required`となり、再構築が必要です。

### v1.1 共有Evidence

`--base-bundle-id`を付けると、task contract、Proof policy、Fact budgetが一致する
Bundle間だけDeltaを返します。path、行範囲、content hash、Evidence classがすべて
一致したFactだけを未変更として抑止します。同一性を証明できないFactは再送し、
baseがない、比較条件が違う場合は`delivery_mode: full`へ戻ります。

```bash
philip proof build --project homecore --task "Adapter timeoutを確認" --json
philip proof build --project homecore --task "Adapter timeoutを確認" \
  --base-bundle-id <previous-proof-bundle-id> --json
philip proof expand <proof-bundle-id> --project homecore \
  --fact <fact-id> --json
philip proof expand <proof-bundle-id> --project homecore \
  --fact <fact-id> --detail --max-bytes 8000 --json
philip proof handoff <proof-bundle-id> --project homecore --json
```

Deltaはbase Bundleを取得できる受取先専用です。別チャットなどがbaseを持たない場合は
full Bundleを使います。`proof expand`は選択済みFactだけを、秘密除去後かつ最大
16KBで返します。`proof handoff`はBundle取得前に判断しないこと、snapshot、coverage、
stale、frontier review、未解決事項を短く伝えます。

### v1.3 “Hermes”

`prepare`はrepositoryをread-onlyで索引し、Task Contract、通常根拠、反証、影響範囲、
stale、品質gateを確認してから、受取先に必要なEvidenceだけを返します。

```bash
philip prepare --project homecore \
  --task "Adapter timeoutを検証" \
  --receiver codex-task-123 --profile compact --json

philip delivery acknowledge <delivery-id> \
  --project homecore --receiver codex-task-123 --json

philip delivery status \
  --project homecore --receiver codex-task-123 --json
```

`receiver`は会話内容ではなく、受取先を区別する任意のopaque IDです。初回または未受領の
Evidenceはfullで返し、受領確認後だけreferenceまたはexact patchを使います。
acknowledgement前に同じ依頼を繰り返した場合は、Evidenceを抑止せず同じprepared
deliveryを返します。prepared deliveryの既定期限は24時間です。

`compact`、`standard`、`review`はEvidence本文の上限を切り替えます。設計、
security、stale、根拠不足などの品質優先条件では、指定にかかわらず`review`へ
拡張します。受取側がbaseを失った場合は、安全側に次を使います。

```bash
philip prepare --project homecore \
  --task "Adapter timeoutを検証" \
  --receiver codex-task-123 --force-full --json
```

exact patchは行操作、base fragment ID、結果hashを持ちます。Philipは送信前に
ローカルで完全復元し、結果hashが一致し、かつfull本文より十分小さい場合だけ採用します。
同じ本文でもfile content hashが変わった場合は、未変更referenceとして扱いません。
Evidenceと品質判定の同一性を証明できない場合はfullへ戻ります。

Hermesの索引はMacのCPU数、system load、電源状態、変更量を確認します。小さい
repositoryやwarm cacheはworker起動費を避けて直列処理し、64MB以上かつ平均256KB
以上の変更だけ最大6 workerで読込とSHA-256計算を並列化します。秘密、DB、Rawは
並列workerにも読み込ませず、SQLiteへのstagingとatomic publishは常に1本です。
現在の判断は次で確認できます。

```bash
philip resources status --json
```

## 主な操作

```bash
tsumu project status --project homecore --json
tsumu context build --project homecore --query "adapter timeout" --json
tsumu context build --project homecore --query "adapter timeout" --max-bytes 6000 --json
tsumu context changed --project homecore --json
tsumu search "reader retry" --project homecore --snapshot 42 --json
tsumu inspect path/to/file.py --project homecore --snapshot 42 --json
tsumu security scan --project homecore --json
tsumu git review --project homecore --json
tsumu storage report --project homecore --json
philip storage inventory --json
philip storage maintain --dry-run --json
# 明示実行。登録repositoryや外部networkには触れません。
philip storage maintain --apply --json
# OS側schedulerから呼ぶ低負荷・単一実行入口。
philip storage maintain --scheduled --json
# macOSで24時間ごとの低負荷保守を登録する明示操作。
philip storage schedule install --interval-hours 24 --json
philip storage schedule status --json
tsumu metrics report --project homecore --json
tsumu route recommend --project homecore --task "Adapter設計レビュー" --json
tsumu plan action --project homecore --kind write --target src/adapter.py --json
philip prepare --project homecore --task "Adapter timeoutを検証" \
  --receiver codex-task-123 --json
philip facts build --project homecore --json
philip proof build --project homecore \
  --task "Adapter timeout設計をテストで検証" \
  --criterion "契約、実装、テストを確認" --json
philip capsule get <proof-bundle-id> --project homecore --json
philip evidence get <fact-id> --project homecore --snapshot 42 --json
philip delta structural --project homecore --base 41 --snapshot 42 --json
philip answer local "execute関数はどこで定義される？" \
  --project homecore --snapshot 42 --json
tsumu analysis graph --project homecore --snapshot 42 --json
tsumu analysis affected adapter.py --project homecore --snapshot 42 --json
tsumu analysis consistency --project homecore --snapshot 42 --json
tsumu logs summarize logs/collector.log --project homecore --json
tsumu homecore adapters --project homecore --json
tsumu homecore health --project homecore --json
tsumu stocks dataset status --project stocks --json
tsumu stocks backtest sma_crossover --project stocks --dataset data/prices.csv --json
```

`git review`はread-onlyで、現在のbranch、設定済みupstreamに対するahead/behind、
未送信commit内の秘密候補・大容量file、作業treeの状態を確認する。remoteのfetchは
行わないため、`push_ready`はlocal tracking refだけに基づく候補判定であり、
commitやpushを実行しない。Git検査が失敗またはtimeoutした場合は安全側にblockする。

継続タスクでは安定した任意のsession IDを付けます。2回目以降は直前Packを自動で
差分baseにし、同じcontent hash・行範囲の根拠は本文を再送しません。

```bash
tsumu context build --project homecore --query "adapter timeout" \
  --session-id codex-task-123 --adaptive-budget --json
tsumu session status codex-task-123 --project homecore --json
```

`--adaptive-budget`は指定した`--max-bytes`を上限として、質問をfocused（2.4KB）、
multi-term（5KB）、cross-cutting（8KB）に分類します。明示的な
`--base-pack-id`はsessionの自動baseより優先されます。session IDと台帳はつむの
ローカルDBだけに保存され、対象repositoryには書き込みません。

同じmanifestのrepositoryを繰り返し調べた場合、公開済みsnapshot IDを再利用します。
同じ質問、byte budget、version、base pack条件のContext Packはcache hitとなり、
新しいpublished snapshotやPackを増やしません。`metrics report`の
`snapshot_reuse`で回避回数と処理時間を確認できます。
`session_context`ではsession数、送信済み根拠数、抑制した根拠数を確認できます。

検索順位は、完全一致、複数語一致、正式設計文書、Adapter実装、対応テストの順を
重視します。importだけの行にはpenaltyを適用し、Context Packは文書・実装・テストへ
根拠を分散します。`relevance`は0〜1の正規化score、`reason`は短い選定理由です。

品質検査は、明示承認後だけ秘密・DB・Rawを除いた使い捨てコピーで実行します。
macOS sandboxでネットワークと元repositoryへの書込みを拒否し、CPU、メモリ、時間、
出力サイズを制限します。承認なしでは対象・影響・復元方法を含む計画だけを返します。

```bash
tsumu test --project homecore --json
tsumu test --project homecore --approve-isolated-execution --json
```

`security scan`は値を返さず、位置と種類だけを
`critical`、`warning`、`info`へ分類します。変数名や環境変数参照、
`.env.example`だけでは失敗せず、実値らしい秘密または秘密鍵を検出した場合だけ
`passed: false`になります。

つむ自身のテストは追加パッケージなしで実行できます。

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

## Local API

標準ライブラリだけで動く、Codex向けのread-only JSON APIです。対象repositoryを
変更するコマンド、品質検査、Git操作は受け付けません。外部公開を防ぐため
loopbackアドレス以外にはbindできず、既定は `127.0.0.1:8765` です。

```bash
tsumu-api
curl http://127.0.0.1:8765/health
curl -X POST http://127.0.0.1:8765/v1/command \
  -H 'Content-Type: application/json' \
  -d '{"argv":["context","changed","--project","homecore"]}'
```

`POST /v1/command` はCLIと同じ引数を `argv` 配列で受け取り、短いJSONを返します。
リクエスト本文は64 KiB、引数は64個までです。APIは認証機能を持たないため、
リバースプロキシ等でLANやインターネットへ公開しないでください。

## 複数タスクの同時実行

Local APIのTask Coordinatorは依存DAGと固定snapshotを持つread-onlyタスクを最大4件
並列実行します。同じcache keyはsingle-flightで統合され、CPU負荷やMacのバッテリー
状態に応じて並列数を下げます。

```bash
curl -X POST http://127.0.0.1:8765/v1/tasks \
  -H 'Content-Type: application/json' \
  -d '{"project":"homecore","argv":["search","adapter timeout"]}'
curl http://127.0.0.1:8765/v1/tasks/<task-id>/result
```

CLIの`task submit`は短命プロセスで孤児タスクを作らないため、完了またはtimeoutまで
待ちます。継続的な並列実行にはLocal APIを使用します。

## v0.4の品質・推奨・測定

Context Packは`evidence_coverage`、`contradiction_detected`、`stale_snapshot`、
省略候補数、escalation理由、次のquery候補を返します。根拠不足時は断定せず、
設計・横断・本番・security・test失敗・危険操作・矛盾・関連file変更の場合だけ
budget拡張の理由と上限を提案します。cached Packも返却時に根拠fileの鮮度を再確認し、
secret、DB、Rawの内容は読みません。

`route recommend`は説明可能な固定ruleによる推奨だけで、AI、Codex Agent、modelを
起動しません。`plan action`も対象、影響、復元、検証、期限、digestを返すだけで、
書込み、削除、Git、DB、外部API、実機操作を実行しません。Task Coordinatorのstateは
local index/search/context/検査/reportだけを表し、Codex側のstateを複製しません。

v0.4のJSONは`schema_version: "1.1"`と`schema_compatibility: ["1.0"]`を持ちます。
実際の追加取得は`search`または`inspect`へ`--session-id`を付けた時だけ記録します。
旧`additional_retrievals`は互換fieldとして残しますが、過去から復元不能な値は
推測で0にせず`null`です。

```bash
tsumu inspect src/adapter.py --project homecore --session-id codex-task-123 --json
tsumu experiment record --project homecore --data-json \
  '{"route":"tsumu_v04","task_class":"review","cold_or_warm":"cold","total_input_tokens":null}' --json
tsumu experiment report --project homecore --json
```

比較実験はつむなし、v0.3、v0.4、Philip v1を同じschemaで記録します。実測tokenを取得できない
場合は`null`とし、`bytes / 4`は`estimated_tokens`として分離します。記録は対象repo
ではなく既存のつむ`runs`領域へ保存し、read-only Local APIはreportだけ公開します。

## v1.0 Evidence Compiler

Factは`fact_id`、snapshot、path ID、行範囲、content hashを持ち、必ずimmutable
snapshotの原文へ戻れます。protected分類の内容はFactにしません。Fact Graphはcacheが
壊れてもsnapshotから再構築可能です。

Proof BundleはTask Contractの合格条件に対して、contract、implementation、test、
counter-evidenceのCoverage Matrixを作ります。反証探索は常に実行し、必要な種類が
欠ける、関連fileがstale、または判断が必要な場合はローカル完結せず圧縮を緩めます。
Task Contractが変更fileや差分の確認を求める場合は、対象snapshotの追加・変更fileを
検索scoreより先に選びます。選択できない変更fileは`changed_files`と`unresolved`へ
残し、無関係な実装でcoverageを満たしません。risk判定にはacceptance criteriaも含め、
IndexedDBやmigrationをDB変更として安全側に扱います。
architecture、security、本番、Git履歴、DB、削除、外部API、実機に関する質問は、
coverageが十分でも`frontier_review_required`となり、削減率より確認を優先します。
Task Capsuleは本文を再送せず、claim、coverage、未解決事項、Fact IDだけで作業を
再開するための短い台帳です。

`facts build`は既定では全FactをJSONへ出さず、件数と10件のpreviewだけを返します。
詳細は`proof build`で選び、必要なFactだけ`evidence get`で展開します。
`answer local`は定義場所・件数・変更fileなど検証可能な事実照会だけを対象とし、
設計判断や品質gateを満たさない質問はCodexへ残します。

### v1.0.1の設計タスク安全化

`設計`、`判断基準`、`評価基準`、`方針変更`を含むタスクはarchitectureとして
自動分類します。構造上のCoverage Matrixが揃っていても、Fact本文を人間または
frontier reviewが確認する前は`evidence_coverage: partial`です。

設計タスクでは`frontier_review_required`と`compression_relaxed`を必ず有効にし、
明示上限がなければFact budgetを7件から14件へ拡張します。Proof Bundleには
`structural_evidence_coverage`、`substantive_evidence_verified`、
`decision_readiness`、影響範囲、最大2件のredact済み反証候補、未解決理由を返します。
v1.0.0で保存されたProof Bundleは最終根拠として再利用せず、v1.0.1 policyでの
再構築を要求します。

### v1.1のDelta・Expand・Handoff

Proof Bundleの`schema_version`は`2.1`です。Delta Bundleは`added_facts`、
`updated_facts`、`removed_fact_ids`、`quality_changes`を分離し、未変更Fact本文を
含めません。変更のないFact数、full/transmitted/suppressed bytes、reduction rateを
実測値として返します。`transmitted_bytes`は循環する自己計測を避けるため、
測定用`metrics`自身を除いたdelivery payloadのUTF-8 JSON bytesです。

Factのあるfile内で別箇所だけが変わった場合も、file content hashが変わるため安全側に
再送します。行移動など同一性を証明できない場合も追加・削除として扱います。削減率より
Evidence recallを優先し、比較不能時はfull Bundleへフォールバックします。

## Thoth Savings Ledger

`philip prepare`はDeliveryと同時に、Evidence本文を持たない測定sessionを自動開始します。
ACK、`savings finish`、または期限切れで締め、ACKされていない送信候補を確定削減へ
数えません。既存Delivery、Context Pack、index/followup/verification runは由来付きで
backfillしますが、受領確認のない過去Packは`historical_generated`として分離します。

```bash
philip savings report --project homecore --json
philip savings report --all-projects --summary --json
philip savings report --project homecore --recent-days 7 \
  --task-class testing --receiver codex-task-123 --route philip_v14 --json
philip savings report --project homecore --summary --json
```

`hard_measured`はDelivery bytes、ACK、reference/patch/cache、snapshot reuse、local
runtimeと、外部から明示された実token・実時間だけです。`estimated`はversion付き
bytes→token推定と、再走査・Evidence再送を避けた根拠から算出する時間rangeです。
`counterfactual`は同じTask Contract digestについて`without_tsumu`と比較対象の
実測A/Bが揃った場合だけ返し、それ以外は`null`です。改善cycleの解除にはさらに、
比較対象のtestとacceptance criteriaが成功し、記録されたquality scoreが基準より
低くないことが必要です。推定値だけでreleaseを推奨することはありません。

Codex等から実測値を取得できた場合だけ追記します。未取得fieldは`null`のままです。

```bash
philip savings finish <measurement-id> --project homecore --data-json \
  '{"total_input_tokens":1200,"total_output_tokens":300,"task_elapsed_seconds":42.5,"request_count":2,"followup_count":1,"rework_count":0,"tests_passed":true,"acceptance_criteria_passed":true}' --json
```

開発投資を登録しない限りROIは`unknown`です。投資時間・費用を登録した場合も、
実A/Bがなければ回収率と損益分岐は推定rangeとして表示します。

```bash
philip savings investment --project homecore --data-json \
  '{"development_hours":120,"development_cost":600000,"currency":"JPY","labor_value_per_hour":5000,"source":"owner_record"}' --json
```

Thoth自身の開発token・時間を実測値で登録し、2倍回収gateと通知を設定します。

```bash
philip savings cycle configure --version 1.4.0 --codename Thoth \
  --development-tokens <actual> --development-seconds <actual> --json
philip savings cycle status --json
philip savings notify install --interval-hours 3 --json
philip savings notify acknowledge --version 1.4.0 --json
```

通知は開発を自動開始しません。初回通知後、明示的にacknowledgeするまで24時間ごとに
再通知します。確認処理はrepositoryを再索引せず、外部通信やAI起動も行いません。

### v1.4.1 緊急パッチ

v1.4.1では、実測比較が揃うまで回収状況が`null`のまま沈黙する問題を修正しました。
正式な更新条件は変えず、品質確認済みの実測トークンと実測時間だけがgateを解除します。
一方、転送抑止量による`provisional_savings`を別枠で表示します。索引で再利用した
bytesは、AIへ送信されたとは限らないため
`potential_repository_reread_tokens_avoided`という参考値へ分離し、
回収見込みの判定には使用しません。

`recovery_status`は`measurement_setup_required`、`collecting`、
`forecast_reached`、`verified_reached`を区別します。開発費が未登録なら設定不足、
推定2倍では「回収見込み」、実測2倍では「正式達成」と通知します。
推定値だけで次の開発を自動開始することはありません。

## プロジェクト記憶と調査レシピ

設計判断、命名、禁止事項、障害対策はsnapshot・根拠・confidence・期限付きで保存
できます。調査レシピはread-onlyコマンドの再実行計画だけを保存し、自動実行しません。

```bash
tsumu memory save decision "Adapter timeout" "Timeout is 5 seconds" \
  --project homecore --snapshot 42 --json
tsumu memory search "timeout" --project homecore --json
tsumu recipe save adapter-check --project homecore \
  --steps-json '[{"argv":["rg","Adapter","src"]}]' --json
```

設計と安全モデルは [docs/DESIGN.md](docs/DESIGN.md) を参照してください。
v1.3 “Hermes”への更新は
[docs/UPGRADE_V13.md](docs/UPGRADE_V13.md)を参照してください。
v1.4 “Thoth”への更新は
[docs/UPGRADE_V14.md](docs/UPGRADE_V14.md)を参照してください。
v2.0への更新とrollbackは
[docs/UPGRADE_V2.md](docs/UPGRADE_V2.md)を参照してください。
v2.1への更新、保守の停止条件、v2.0へのrollbackは
[docs/UPGRADE_V21.md](docs/UPGRADE_V21.md)を参照してください。
01_相談・設計と02_実装・検証の共通運用は
[docs/OPERATIONS.md](docs/OPERATIONS.md)を参照してください。
v0.4からの更新は [docs/UPGRADE_V1.md](docs/UPGRADE_V1.md) を参照してください。
利用中のv0.2から安全に切り替える手順は
[docs/UPGRADE_V03.md](docs/UPGRADE_V03.md)を参照してください。
