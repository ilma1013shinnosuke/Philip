# Philip v1.4 “Thoth” 移行手順

ThothはHermesへの加算です。差分インストールは行わず、検証済みのfull wheelを
再インストールします。既存project、snapshot、Context Pack、Proof Bundle、
Delivery、receiver ledgerは維持されます。

## v1.4.1 緊急パッチ

v1.4.0では、開発費または同一タスクの実測比較がない場合、2倍回収gateが
`null`のまま通知しませんでした。v1.4.1は正式gateを緩めず、次を追加します。

- 開発費未登録を`measurement_setup_required`として通知
- 転送抑止量による保守的な回収見込みを正式実測と分離
- 推定2倍と実測2倍で通知文を分離
- 索引再利用bytesは参考値とし、AI token回収gateへ算入しない
- 開発費を登録し直した時に古い通知状態をリセット

推定値は次の開発を自動開始せず、正式gateを解除しません。

## 出荷前確認

```bash
python3 -m venv /temporary/path/philip-v14-check
/temporary/path/philip-v14-check/bin/pip install --no-deps \
  tsumu_dev_companion-1.4.1-py3-none-any.whl
/temporary/path/philip-v14-check/bin/philip --version
/temporary/path/philip-v14-check/bin/tsumu --version
```

両入口が`1.4.1`を返すこと、wheelだけの環境で全module import、`project status`、
`proof build`、`prepare`、acknowledgement、Savings report、cycle statusが成功することを
確認します。登録repositoryを使う実地確認では一時`WORKBENCH_HOME`を使用します。

## 開発費と通知

実測できた開発token・秒数だけを登録します。取得できない値は推測せず未登録にします。

```bash
philip savings cycle configure --version 1.4.0 --codename Thoth \
  --development-tokens <actual> --development-seconds <actual> --json
philip savings notify install --interval-hours 3 --json
```

gateは品質確認済みの実A/Bだけを用い、token・時間を両方2倍回収するまで解除されません。
通知は達成時に1回、その後は次のacknowledgeまで24時間ごとです。

```bash
philip savings cycle status --json
philip savings notify acknowledge --version 1.4.0 --json
```

## DBと負荷

初回接続時に`savings_measurements`、`savings_investments`、
`improvement_cycles`と検索用indexを加算します。変更対象はPhilipのlocal DBだけです。
通知確認は3時間ごとに短いSQLite集計を行い、repositoryの索引や外部通信はしません。

## ロールバック

v1.3のfull wheelを再インストールできます。v1.3はThothの追加tableを参照しません。
登録repository、Git、project DB、外部API、実機には書き込みません。
