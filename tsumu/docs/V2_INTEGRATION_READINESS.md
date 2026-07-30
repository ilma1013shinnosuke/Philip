# v2ローカル実装checkpoint

## 完了

- v1.6：Savings、platform path、macOS通知、分類、測定、reporting、policy、
  storage、backfillを責務分離した。
- v1.7：決定的Task Contract、risk/route、代替比較、安全停止、read-only CLI/APIを
  実装した。
- v1.8：commit・依存・設定・入力hashのfingerprint、成功・秘密なし・30日以内の
  完全一致reuse、64KB summary cache、200MB pruning、read-only確認/reportを実装した。
- v1.9：一方向handoff、Codex fallback、会話・秘密非保存、入力済みproject状態の
  競合・heavy負荷検出、read-only CLI/APIを実装した。
- sanctum向け配置物、要件、隔離検証、停止条件を`SANCTUM_VALIDATION.md`へ記録した。
- v2：上記を`development_control.py`のprepare/finalize経路へ統合し、安全停止、
  完全一致reuse、handoff、検証gate、Savings測定参照を一つのschemaで接続した。

## release前の残件

1. Geminiの実際の利用可否・失敗情報を取得する承認済みconnector境界を決める。
2. HESTIA、PLUTUS、KURAの状態を外部変更なしで取得する正本経路を決める。
3. v1.8 cacheを通常タスクで観測し、誤再利用0、30日TTL、200MB上限を確認する。
4. sanctumで承認済みclean-wheelの実機検証を行う。
5. commit、push、release、deploymentの承認を得る。

## release・rollback契約

- package versionは`2.0.0`へ更新済みで、正式CLIと互換CLIは同じversionを返す。
- 配布名、CLI、既存保存先を維持し、DB変更は`reuse_results`の加算だけとする。
- 移行、隔離検証、停止条件、v1.5への復旧手順は`UPGRADE_V2.md`を正本とする。
- v1.5はv2の加算tableを参照しないため、rollback時にDB tableを削除しない。
- wheel hash、作成元commit、全高保証gate、sanctum結果が揃うまで公開しない。

## 現在の停止条件

上記1、2、4、5はユーザー判断または外部状態を必要とするため自動実行しない。
v2ローカル統合とversion更新は完了したが、commit、push、release、deploymentは
開始しない。

## 限定release監査（2026-07-30）

- source CLIは`2.0.0`を返し、`philip`、`tsumu`、`workbench`は同じentry pointを使う。
- wheel metadata、package version、packaging testの期待値は`2.0.0`で一致する。
- README、`SANCTUM_VALIDATION.md`、`UPGRADE_V2.md`の入口、互換、停止条件、
  rollback方針は一致する。
- packaging限定test、差分検査、README link検査、追加文書の限定秘密pattern検査が成功した。
- 既存194件、全秘密検査、clean-wheelの成功結果は、コード差分が同じ条件では再利用する。
  README変更後の最終wheel hashとclean-wheelは公開候補を作る時に一度だけ更新する。

秘密なしhandoff schemaの監査結果：

- Task Contract：`tc-f1e3159a4ba7329976391bc1`
- Handoff：`ho-0b82c186c58a47cb995db00c`
- route：`codex_only`
- control finalize：`done`
- 外部書込み、AI実行、会話・秘密・生ログ保存：なし
- finalizeのmeasurement IDはschema演習用で、DBへ保存した実測値ではない。

## 最短release手順

1. 未commit差分を意味reviewし、承認対象commitを確定する。
2. 承認後、commitを作成し、そのcommitから同じ決定的wheelを再生成してhashを照合する。
3. 承認後、sanctumで`SANCTUM_VALIDATION.md`の隔離検証を行う。
4. 結果をreviewし、push、releaseを個別承認後に実行する。

## 最終full gate（2026-07-30）

現在のv2未commit差分に対し、公開・sanctum操作なしで各gateを1回実行した。

- full test：194件成功
- Philip security scan：成功（critical 0、秘密値出力なし）
- `git diff --check`：成功
- clean wheel：`tsumu_dev_companion-2.0.0-py3-none-any.whl`
- wheel SHA-256：`3df9845a9ebb593facaa5c2cf19d571a3e05342ec3ea3509ca348616f004bde5`
- network依存なしのclean install、全39 module import、正式・互換CLI smoke：成功
- Task Contract、reuse、portfolio、control、handoffのinstalled-wheel smoke：成功
- dummy secretのCLI・JSON出力への漏えい：なし
- v1.5 full wheelへの再インストール：成功
- v1.5からv2作成stateのproject status読取：成功

最終文書追記はwheelへ同梱されずsource codeとmetadataも変更しないため、上記wheel hashと
実行結果を維持する。承認対象commit確定後は全gateを重複せず、commit由来wheelの
決定的hash照合とsanctum検証だけを行う。
