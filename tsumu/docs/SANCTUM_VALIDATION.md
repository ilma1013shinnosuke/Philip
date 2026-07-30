# sanctum配置・検証手順

## 境界

sanctumはアプリ実行・実機検証専用とし、Philip開発repositoryの正本にはしない。
今夜はsanctum自体を変更せず、承認後にclean-wheelだけを隔離環境へ配置する。

## 必要物

- clean環境で生成し高保証gateを通過したPhilip wheel
- Python 3.11以上
- repository外の一時virtual environment
- repository外の空の`WORKBENCH_HOME`
- 秘密を含まない小さなfixture repository

package versionはローカル導入承認後`2.0.0`へ更新した。公開release、push、
deploymentは別の承認対象である。

## 実行順

1. wheelのSHA-256と作成元commitを記録する。
2. network installを使わず、`--no-deps`で一時virtual environmentへ入れる。
3. `philip --version`、`tsumu --version`の互換入口を確認する。
4. fixtureを登録し、index、proof、prepare、acknowledge、Savings reportを実行する。
5. `task contract`、`reuse report`、`handoff build`、`control prepare/finalize`が
   read-onlyで応答し、AIや外部送信を開始しないことを確認する。
6. `.env` fixtureのdummy secretが標準出力、JSON、DB summaryへ現れないことを確認する。
7. 作成した一時virtual environmentと一時stateだけを削除する。

## 合格条件

- wheel内の全moduleをimportできる。
- 正式・互換CLIが同じversionを返す。
- 既存schema互換、旧データ読取、秘密非表示、read-only境界が維持される。
- Task Contractの不明・高riskが`blocked`になる。
- reuseは完全一致・成功・秘密なし・30日以内だけを返す。
- handoffは一方向schemaを返すだけで、AI、外部service、実機操作を開始しない。

## 停止条件

署名不一致、wheel hash不一致、秘密露出、既存data変更、network要求、管理者権限要求、
schema破損、外部送信のいずれかがあれば停止し、一時環境を保持して原因だけを報告する。
