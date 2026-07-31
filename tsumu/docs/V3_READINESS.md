# Philip v3.0.0 scope・将来自動化gate

- `status: RELEASE_READY`
- `baseline: v2.1.0`
- `release_scope: anonymous_advisory`
- `updated: 2026-07-31`

v3.0.0は匿名観測とadvisory推薦を正式範囲とする。task実行、承認付与、外部操作は
行わず、feature flagは初期OFFとする。実測条件はrelease条件ではなく、将来の
自動route選択を検討するgateとして維持する。

## 実装済みTask Contract

### TC-P3-01 匿名観測

- 目的: 通常タスクのtoken、時間、品質、手戻り、承認負担を本文なしで集計する。
- 対象: `v3_observation.py`。
- 完了: 入力順に依存せず、不明値を保持し、個別recordを返さない。
- 防御: 完全schema・集計不変条件・改変検知を再検証し、1件と1000件合計を有限値に制限する。
- 限界: 改変検知は外部の実測由来を証明しない。実運用では承認済み統合境界が由来を保証する。
- 禁止: DB保存、repository scan、AI、外部通信、task本文・秘密の受入。

### TC-P3-02 決定的推奨

- 目的: 同条件から同じroute、根拠、反証、confidence、未確認を返す。
- 対象: `v3_policy.py`。
- 完了: 失敗実績のあるrouteを除外し、高riskは固定でfrontier reviewへ送る。
- 禁止: AI起動、承認代行、synthetic結果の実運用昇格。

### TC-P3-03 feature flag限定自動化

- 目的: 低risk・可逆・反復済みrouteの選択だけを限定自動化する。
- 状態: coreは実装済みだがv3.0.0では初期OFFで、自動route選択は未提供。
- 将来gate: observed 20件、30%以上、品質・負担非悪化、feature flag、人間の採用policyを要求する。
- 防御: 完全な観測から推奨を内部再計算し、渡された推奨と完全一致しない場合は拒否する。
- 境界: task実行、外部操作、承認付与は常にfalse。flag無効化で固定ruleへ戻る。

### TC-P3-04 開発摩擦の軽量観測

- 目的: Philipが待ち時間や手戻りを増やす箇所を安全な集計値で見つける。
- 対象: `v3_friction.py`。
- 完了: 最大1000件を線形集計し、DB、repository、network、本文を読まない。
- 出力: `PROJECT_UPDATE`の5項目に合わせ、改善codeだけを開発室へ返せる。

### TC-P3-05 匿名shadow runner

- 対象: `python3 -m local_workbench.v3_shadow`。
- 入力: 標準入力の厳格JSONだけ。task本文、ID、path、秘密、重複key、非有限値を拒否する。
- 出力: 匿名集計、将来gateの状態、advisory推薦だけ。raw recordを返さない。
- 境界: DB、schema、cache、network、外部書込みを行わず、feature flagは常に初期OFF。

## 将来の自動route選択gate

### TC-P3-06 自動route選択判定 — LOCKED

次の全条件を匿名の通常タスク実績で確認する。

- 通常タスク20件以上
- test・完了条件を満たした実測token削減30%以上
- 所要時間、手戻り、不具合、承認負担が非悪化
- 月間保守3時間以内
- 反復する自動化候補があり、開発費を回収可能

全条件合格後も返す状態は`ready_for_human_automation_decision`であり、自動で有効化しない。

## 未実装・承認境界

### TC-P3-07 現行経路への統合

- 対象: measurement DB/schema、CLI/API、既存control・handoffへの接続。
- 影響: 保存形式と公開契約が増え、v2.1利用者との互換確認が必要になる。
- rollback: 加算schemaを残して旧版から無視するか、変更前DBへ戻す。自動downgradeしない。
- 検証: 全test、秘密検査、差分検査、clean-wheel、旧data、CLI/API、v2.1 rollback。
- 判定: 対象を明示した利用者承認まで着手しない。

### TC-P3-08 複数runner

- 対象: macOS以外のrunner登録、実process、OS固有path、負荷・失敗隔離。
- 影響: 外部tool、OS、依存、実行環境へ範囲が広がる。
- rollback: runnerを無効化し、Macの固定ruleと既存CLIへ戻す。
- 検証: 共通contract、OS別clean環境、network・秘密・timeout、失敗隔離。
- 判定: 実需要、対象runner、依存、実行機の個別承認まで着手しない。

### TC-P3-09 再発防止候補

確認済みの失敗傾向をtest、schema、lint、policy候補へ変換する。候補生成は実行せず、
根拠、反証、影響、rollbackを人間reviewへ渡す。実測傾向が集まるまで実装しない。

## v2系の残務

- v2.2以降のadapterは実需要と代替調査が確定した対象だけ実装する。
- Gemini利用可否と各project状態の外部取得は、connector境界が未確定である。
- v2.1の24時間保守、500MB目安、誤削除0は通常利用で継続観測する。

## 現在の検証と戻し方

- v3・packaging局所22件、全体230件が合格。loader、静的集計、実行数も230件で一致。
- 匿名20件fixtureをstdinからshadow実行し、40%削減集計と自動化無効を確認済み。
- 3.0.0 wheelのnetworkなしclean install、全46 module import、version、shadow smokeが合格。
- Philip自身の機能は独立した`unittest`で確認し、Philipの判定だけに依存していない。
- package versionは3.0.0。DB、schema、cache、既存CLI/API、外部状態は変更しない。
- v3はdata migrationを行わない。flagをOFFのまま停止し、v2.1 wheelを再導入して戻せる。
