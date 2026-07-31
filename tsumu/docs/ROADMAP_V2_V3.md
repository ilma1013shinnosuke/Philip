# Philip v2〜v4 ロードマップ

## 1. 最終目標

ChatGPT Plusの小さな利用枠でも、品質を落とさず大きな開発成果を得られる
共通開発基盤を作る。

Philipは人間との会話を置き換えない。各プロジェクトのチャットから、決定事項、
作業依頼、進捗、結果、未解決事項だけを構造化して受け取り、調査、振り分け、
検証、再利用、短い報告を担当する。会話全文は保存しない。

## 2. 共通原則

- 設計と互換方針は先に確定し、実装は小さくリリースする。
- 最初にファイル、名称、モジュール境界を整理する。
- 既存CLI、DB、Evidence schema、保存データを壊さない。
- 各リリースはrollback可能にし、機能フラグで段階導入する。
- 関連テストを先行し、同一commit・同一条件の成功結果は再利用する。
- 生ログや会話全文を複製せず、要約、hash、条件、結論だけを保存する。
- キャッシュは30日、200MBを上限とし、古いものから削除する。
- 通常処理は直列を基本とし、重い処理をMac上で同時実行しない。
- push、release、deployment、実機操作は人間の明示承認を必要とする。

## 3. v2までの3週間

### v1.6「構造整理」— 第1週

目的は、今後の変更量と保守費を減らすことである。

- 旧Tsumu名称、互換入口、保存先を棚卸しする。
- 正式名称Philipと互換名称を明確に分離する。
- `savings.py`などの巨大モジュールを責務単位に分割する。
- core、policy、storage、measurement、delivery、adapterを分離する。
- macOS固有処理をadapterへ隔離する。
- DB、CLI、schemaの互換テストとrollbackを維持する。

完了条件：

- 動作変更を伴わない構造整理が終わる。
- 全既存テストが通る。
- 旧データをそのまま読める。
- 変更前へ戻せる。

実装checkpoint（2026-07-30）：

- platform path、macOS通知、task分類、Savingsの純粋関数、測定、reporting、
  policy、storage、legacy backfillを独立moduleへ分離した。
- 公開CLI、schema、旧保存先、旧データbackfillの互換性を維持した。
- 全test、秘密検査、差分検査、clean-wheelを通過し、v1.6実装条件を満たした。
- package version更新、commit、release、deploymentは別途人間承認後に行う。

棚卸し基準点：

- 正式CLIは`philip`、`tsumu`・`workbench`と配布名`tsumu-dev-companion`は互換面として維持する。
- macOSの`Application Support/Tsumu`、XDGの`tsumu`、`WORKBENCH_HOME`は既存データ互換のため維持する。
- 最大moduleは`savings.py`、次いで`evidence.py`、`cli.py`、`delivery.py`であり、公開関数とschemaを変えず責務単位で分離する。
- 最初の構造変更は、既存保存先の決定をplatform adapterへ分離し、`store.py`からOS分岐を除く。
- `savings.py`の最初の分離は、時刻・hash・JSON・数値正規化の純粋関数を独立させ、公開関数と保存schemaを維持する。
- macOS通知とlaunchd生成はadapterへ隔離し、Savings Ledgerの判定・DB処理とOS操作を分離する。
- 測定用のtask分類は決定的な独立moduleへ分離し、v1.7の司令塔から再利用できる境界にする。
- Delivery測定の整形・推定・入力検証は純粋なmeasurement moduleへ分離し、ledgerのDB責務と切り離す。
- 測定結果の分類とreport整形は純粋なreporting moduleへ分離し、DB読取と切り離す。

### v1.7「タスク司令塔」— 第1〜2週

実装checkpoint（2026-07-30）：

- `V1_7_ALTERNATIVE_REVIEW.md`で既存共通部品、標準ライブラリ、外部候補、
  workflow service、設定変更を比較し、追加依存なしの再利用方針を採用した。
- 決定的なTask Contract生成と、事実未提示時に新規実装を許可しない代替比較の
  coreを`task_contract.py`へ追加し、read-only CLI/APIへ統合した。
- 不明、高risk、既存代替の採用判断が必要な場合は`blocked`を返し、AIや実行処理を
  起動しない。
- 同一入力・同一候補の決定性、read-only実行、高risk停止をtestで固定し、v1.7の
  core完了条件を満たした。実際の外部候補調査と最終採否は人間に残す。

- 依頼を短いTask Contractへ変換する。
- タスクの種類、危険度、必要Evidence、完了条件を決定する。
- 新規実装前に、既存library、OS標準機能、API・外部service、既存共通部品、
  設定変更で代替できるかを決定的に確認する。
- 代替候補は適合性、license、安全性、保守状況、容量、依存・移行riskを短く比較し、
  有利なら新規実装ではなく採用提案を返す。最終選択は人間に残す。
- 単純作業、通常実装、難題を分類する。
- AI、モデル、推論量、必要ツールの推奨経路を返す。
- 人間の高リスク判断を自動化しない。
- 各プロジェクトのAGENTS.mdと固有規則を優先する。

完了条件：

- 同じ入力から同じ振り分け結果を返す。
- 同じ候補情報から同じ代替比較と推奨理由を返す。
- 不明・高リスク時は安全側に停止する。
- AIを呼ばずに機械的に決められる処理はローカルで完結する。

### v1.8「再利用基盤」— 第2週

着手checkpoint（2026-07-30）：

- commit、依存、設定、入力hashを必須条件とするfingerprintと、成功・秘密なし・
  30日以内の完全一致だけを再利用するpolicy coreを`reuse.py`へ追加した。
- 200MB上限、30日TTL、秘密または不明な内容の即時削除、古い順削除を決定的に
  計画する。
- summaryを64KB以下、秘密fieldなし、成功結果だけに限定して加算的DB tableへ保存し、
  read-only CLI/APIの完全一致確認と容量reportへ統合した。
- 既存の関連test選択と組み合わせ、削除後再構築可能なv1.8 core条件を満たした。

- 同一調査、Evidence、ログ解析、成功テストをfingerprintで識別する。
- commit、依存関係、設定、入力hashが一致する場合だけ再利用する。
- 変更箇所に関連するテストを先に選択する。
- 条件が変わった結果だけを無効化する。
- 生ログ、秘密情報、巨大出力をキャッシュしない。
- 保存容量、期限、削除結果を短く報告する。

完了条件：

- 古い結果を誤って再利用しない。
- キャッシュを削除しても再構築できる。
- 200MB上限を超えない。
- 再利用による品質低下がない。

### v1.9「AI連携・全体調整」— 第2〜3週

着手checkpoint（2026-07-30）：

- Task Contract、Fact ID、反証、未解決、対象file、禁止操作、検証、次作業、
  完了条件だけを一方向に渡す`handoff.py`を追加した。
- 長文かつGemini利用可能時だけGemini一回→Codexとし、利用不能・短文時は
  Codex単独へ決定的にfallbackする。AI実行や会話保存は行わない。
- read-only CLI/APIへ統合した。
- `portfolio.py`で入力済みのproject状態、共有target、同時heavy負荷を決定的に集約し、
  read-only CLI/APIへ統合した。外部状態の自動取得とGemini利用枠検出は未着手である。

- Geminiは長文整理、分類、比較候補の作成を担当する。
- Codexは原典確認、実装、テスト、最終検証を担当する。
- Philipは受け渡しschema、重複防止、品質gateを担当する。
- Gemini無料枠の残量と失敗を検出し、利用不能時はCodex単独へ戻す。
- HESTIA、PLUTUS、KURA、Philipの進捗と競合を短い状態として集約する。
- 複数プロジェクトへの変更は、対象ごとの固有規則を確認してから行う。

完了条件：

- AI同士を会話させ続けず、一方向の短い受け渡しで完結する。
- Gemini停止時も開発を止めない。
- 会話全文や秘密情報を保存しない。
- プロジェクト間の競合を変更前に検出する。

### v2.0「開発制御基盤」— 第3週

v1.6〜v1.9を安定した一つの経路として統合する。

実装checkpoint（2026-07-30）：

- `development_control.py`でTask Contract、代替調査gate、再利用、project競合、
  AI handoffを一つのread-only prepare経路へ統合した。
- 不明、高risk、既存代替の採否、project競合はhandoff前に停止する。再利用可能な
  成功summaryがある場合はAI handoffを作らない。
- finalize経路はtest、acceptance criteria、差分、秘密検査の全成功とSavings
  measurement IDを要求し、失敗をDONEとして扱わない。
- read-only CLI/API、全test、秘密検査、差分検査、clean-wheelを通過し、
  v2ローカル実装条件を満たした。
- package versionは`2.0.0`へ更新済み。commit、push、release、sanctum実機検証、
  外部provider接続は別途承認・外部状態確認後に行う。
- `UPGRADE_V2.md`に加算schema、隔離検証、公開停止条件、v1.5へのrollbackを記録した。

```text
人間の依頼
  → Task Contract
  → 必要Evidenceの取得・再利用
  → AI・モデル・テストの振り分け
  → Codexによる実装
  → 自動検証
  → 短い完了報告
  → 効果測定
```

Plus枠での人工的な負荷試験は行わない。Pro期間中に互換性と安定性を確認し、
Plus移行後は通常開発の実測だけを蓄積する。

## 4. v2の効果測定

導入前後それぞれ20件の通常タスクを、文書、定型修正、継続開発、新機能、
新規設計に分類して比較する。厳密なA/Bを常時行わない。

測定項目：

- 1完了タスクあたりの実測または推定トークン量
- 送信文字数、Evidence bytes、AI呼出回数
- 経過時間、人間の作業時間、承認回数
- 調査、テスト、Evidenceの再利用率
- 初回成功率、手戻り回数、最終指摘、不具合
- RAM、保存容量、処理時間

実測値、推定値、参考値を混合しない。ChatGPTプランでタスク別トークンを取得
できない場合は、送信文字数、Evidence bytes、呼出回数、利用枠の減少速度を
代替指標とする。品質または手戻りが悪化した削減は成果に含めない。

予測値：

- Philip不使用との比較：全体平均45〜65%削減、中心予測55%
- 現行Philipとの比較：追加20〜35%削減
- 定型・継続作業：50〜80%削減
- 新規設計・難題：10〜30%削減

固定ベンチマークは月3件以内とし、追加負担を概ね1%以下に抑える。

## 5. v2の資源上限

- Philip本体：150MB以下
- 再利用キャッシュ：200MB以下
- Philip管理データ全体：500MBを目安
- 通常RAM：400MB以下
- 重い処理：1GB以下
- 停止中は常駐プロセスを持たない

Xcode、Android Studio、Blenderなど外部ツールの容量とRAMは別に扱う。

## 6. v2.x「適用範囲の拡張」

v2を通常開発で使用しながら、必要になったものだけ追加する。

### v2.1「ストレージ保守」

優先着手項目（2026-07-30）：

- Philip管理領域全体、DB、WAL、cache、snapshot、content blobを分類して容量監視する。
- 通常時、警告時、上限接近時を分け、500MB目安と内訳、増加量、削除候補を短く報告する。
- 期限切れdelivery、30日超のreuse cache、再構築可能な派生cacheを安全な順序で自動削除する。
- current snapshot、rollbackに必要な直近snapshot、Evidence・Deliveryから参照中のsnapshotは
  保護し、supersededかつ未参照のsnapshotだけを整理する。
- content blobは全参照tableを確認し、未参照であることを証明できる場合だけ削除する。
- 自動保守前にDB integrity、対象件数、回収見込み、保護対象を確認し、失敗時はtransactionを
  rollbackする。
- 定期保守は低負荷・単一実行とし、AI、repository再索引、network、外部送信を開始しない。
- dry-run、明示実行、定期実行を分離し、削除件数、回収bytes、残容量、未処理理由を記録する。
- `VACUUM`等の重い処理は通常削除と分離し、十分な空き容量と明示承認がある場合だけ行う。

完了条件：

- 通常利用で管理領域が500MB目安を継続的に超えない。
- current・rollback・参照中snapshotと既存Evidenceを破損しない。
- 削除後も派生cacheをrepositoryへ書き込まず再構築できる。
- 同時実行、途中失敗、古いDB、WAL使用中でも安全側に停止する。
- 全test、秘密検査、差分検査、clean-wheel、旧データ互換、rollback確認が成功する。

実装checkpoint（2026-07-31）：

- 管理領域全体を変更せずに読む`storage inventory`、削除対象だけを示す
  `storage maintain --dry-run`を追加した。
- 明示実行`--apply`と低負荷時だけの`--scheduled`を分離し、single-flight、
  transaction、前後のintegrity/foreign key検査を必須にした。
- current、projectごとの直近superseded rollback、全外部参照、拡張memory参照を保護し、
  supersededかつ未参照のsnapshotだけを対象にした。
- deliveryとcontent blobは全foreign key参照を列挙し、未参照を証明できる場合だけ削除する。
- AI、repository索引、network、外部送信、`VACUUM`は保守経路から起動しない。
- v2.0以前のDBは新しい履歴tableがなくてもinventory可能とし、必要schema欠損時は停止する。
- package versionを`2.1.0`へ更新し、全209 test、秘密検査、差分検査、決定的wheel、
  networkなしclean install、41 module import、CLI smoke、v2.0 rollbackを通過した。
- 公開後の通常利用では、24時間scheduleの作動、500MB目安、誤削除0を継続観測する。

### v2.2〜v2.9「adapter拡張と安定化」

以下は順番を固定せず、実需要と代替調査を通過した対象だけをminor releaseにする。
未使用adapterを予定だけで実装しない。

- adapter共通契約：capability、入力、出力、unsupported、timeout、秘密非表示、rollbackを
  coreから独立したcontract testで固定する。
- CI結果の取り込み：外部CIをPhilipから起動せず、既存結果の読取・整形・鮮度確認だけを行う。
- iOS/Xcode adapter：build/test結果、signing前の静的状態、Simulator結果を取り込む。
- Android/Gradle adapter：既存Gradle結果と端末非依存の検査を取り込む。
- Raspberry Pi/Linux/ARM adapter：Linux runnerとARM固有結果を分離して扱う。
- Blender、CAD、3D形式検査adapter：形式・依存・生成物の検査をcoreから分離する。
- Windows runner：同じCLI/JSON契約を保ち、OS固有pathとprocess境界だけをadapter化する。
- v2最終安定化：通常20件以上の実測、容量・RAM・保守時間、手戻り、rollbackを確認し、
  将来の自動route選択gateを判定する。

各adapterはPhilip coreから分離し、外部ツールの更新でPhilip全体を変更しない。

## 7. v3「自律改善する家庭システム開発基盤」

v3は、固定ルールで振り分けるv2から、実績に基づいて安全に改善する基盤へ進む。

- タスク実績から、最小コストで品質を満たす経路を推奨する。
- モデル、推論量、Gemini利用、テスト範囲を実測値から調整する。
- macOS、Windows、Linux、iOS、Android、Raspberry Piのrunnerを統合する。
- プラグインの互換性、更新影響、保守費を管理する。
- 全プロジェクトの依存関係、優先順位、競合、資源使用量を統合する。
- 失敗傾向をテスト、schema、lint、policyへ変換して再発を防ぐ。
- 人間が決めるべき価値判断、安全判断、公開判断は残す。

将来の自動route選択gate：

- v2を通常タスク20件以上で使用している。
- 品質を維持した実測削減が30%以上ある。
- 手戻り、不具合、承認負担が悪化していない。
- v2の保守負担が月3時間以内である。
- 自動化対象が繰り返し発生し、追加開発費を回収できる。

v3は一括実装せず、次の順で段階releaseする。1と2をv3.0.0の正式範囲とし、
3以降は将来gateと個別承認を必要とする。

1. **観測**：既存の匿名化した実績だけを集計し、品質、費用、時間、再利用率を表示する。
2. **推奨**：同じ条件から同じ経路を返し、根拠、反証、confidence、未確認を併記する。
3. **限定自動化**：低risk・可逆・反復済みの経路だけをfeature flag付きで自動選択する。
4. **複数runner**：contract testを通過したrunnerだけを登録し、負荷・競合・失敗を隔離する。
5. **再発防止**：確認済みの失敗傾向だけをtest、schema、lint、policy候補へ変換し、
   採用は人間review後に行う。

v3.0.0 checkpoint（2026-07-31）：

- package versionを3.0.0とし、匿名観測、決定的advisory推奨、stdin専用shadow runnerを
  正式範囲にした。既存CLI/API、DB、schema、cacheは変えない。
- feature flagは初期OFF。synthetic結果は将来の自動route選択gateを解除しない。
- Philip自体が足かせになる箇所を、本文なしのdelay・retry・followup・reason codeで
  軽量集計し、開発室へ5項目で返すcontractを追加した。
- 匿名20件fixtureで40%削減を集計しても、feature flag OFFとsynthetic由来により
  自動route選択・task実行が解除されないことをshadow実行で確認する。
- v3・packaging局所22件、全体230件、clean wheel install、全46 module import、
  version・shadow smokeを確認した。
- 既存CLI/API・DB統合、複数runner、再発防止候補は未実装で、個別Task Contractと承認境界を
  [`V3_READINESS.md`](V3_READINESS.md)に記録した。

v3でも、人間が決める価値・安全・費用・公開・実機制御を自動承認しない。学習やAIが
停止しても、固定rule、既存CLI、安全gate、rollbackが動作し続けることを不変条件とする。

## 8. v4構想（方向性確定・正式化未了）「Portable Philip」

v4では、Philip coreをOS非依存に保ち、OS固有機能を交換可能なadapterとして利用する。
portable化の方向性と安全境界は以下で固定する。対象OS、配布形式、署名・更新方式は
v2・v3の実測と需要を確認してから正式仕様を決める。

- 索引、Evidence、policy、measurement、schemaは共通coreに置く。
- ファイル監視、秘密保管、通知、電力・CPU制御、process隔離、OS標準検索は
  capability contractを満たすOS別adapterへ隔離する。
- 起動時に利用可能なcapabilityを検出し、未対応機能を安全に`unsupported`として返す。
- macOS、Windows、Linuxごとに、必要runtimeを同梱したportable artifactを提供する。
- 管理者権限、system-wide install、自動的な設定変更を原則不要にする。
- 同一の万能binaryを強制せず、OS別artifactで同じCLI・Local API・JSON schemaを保証する。
- データ保存先は明示設定でき、標準形式でexport・restoreできるようにする。
- OS adapterが失敗してもcore、登録repository、既存データを破損しない。
- Macを正規の開発環境とし、sanctum等のLinux機は実行・検証先として分離する。
- portable版の導入は既存版を上書きせず、side-by-side検証後に切り替えられるようにする。

品質維持条件：

- coreの決定的な同一入力・同一出力テストを全OSで共有する。
- adapter contract testとOS別の実環境回帰テストを通過したcapabilityだけ有効化する。
- 未対応機能を品質の低い代替処理で装わない。
- portable版をclean環境から起動し、CLI、Local API、秘密非表示、read-onlyを検証する。
- 署名、更新、依存物、データ保存先、rollbackをOSごとに検証する。

v4正式化の判断条件：

- 2つ以上のOSで継続利用する実需要がある。
- OS adapter化による保守費が、重複実装の保守費より小さい。
- portable配布が通常版と同じ品質gateを通過する。
- 容量、起動時間、RAM、更新負担がv3の軽量性を損なわない。

## 9. リリース判定

各リリースは次をすべて満たす場合だけ完了とする。

- 完了条件と関連テストが成功している。
- 既存データ、CLI、schemaの互換性を確認している。
- rollback方法を検証している。
- 推定値を実測値として報告していない。
- 未検証事項と残存リスクを明示している。
- 次の版が、測定された効果または必要性に基づいている。
