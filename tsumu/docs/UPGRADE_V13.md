# Philip v1.3 “Hermes” 移行手順

Hermesはv1.1への加算です。既存project、snapshot、Context Pack、session、
Fact、Proof Bundleを維持します。差分patchによるpackage更新は行わず、full wheelを
再インストールします。

## 更新

```bash
python3 -m venv /temporary/path/philip-check
/temporary/path/philip-check/bin/pip install --no-deps \
  tsumu_dev_companion-1.3.0-py3-none-any.whl
/temporary/path/philip-check/bin/philip --version
/temporary/path/philip-check/bin/tsumu --version
```

両入口が`1.3.0`を返すことを確認します。実利用環境へ入れる前に、wheel単体の新規
仮想環境で全内部module import、`project status`、`proof build`、`prepare`を確認します。
配布wheelは`python3 scripts/build_wheel.py`でネットワークを使わず再現可能に生成し、
全`src/local_workbench/*.py`とRECORDのhashを出荷試験で照合します。
クリーン環境では、その環境のPythonで
`scripts/smoke_installed_wheel.py --bin-dir <venv>/bin`を実行し、両入口、全module、
`project status`、`proof build`、`prepare`、acknowledgement、秘密非表示を検証します。

Hermesは索引時に空きCPUを自動評価します。AC接続の10 logical CPUでは最大6 workerを
候補にしますが、小さいrepositoryやwarm cacheは直列のままです。大容量変更だけを
並列読込し、SQLite公開は直列化されるため、移行時に設定値を変更する必要はありません。

## 初回delivery

```bash
philip prepare --project homecore \
  --task "Adapter timeoutを検証" \
  --receiver codex-task-123 --profile compact --json
```

受取先がdeliveryを取得できたことを確認してからacknowledgeします。

```bash
philip delivery acknowledge <delivery-id> \
  --project homecore --receiver codex-task-123 --json
```

次回から、同一性を証明できたEvidenceと品質summaryだけがreference化されます。
acknowledgement前、期限切れ、receiver不一致、file envelope変更、hash不一致では
省略しません。

受取先がbase deliveryを失った場合は、推測でreferenceを解決せずfullを要求します。

```bash
philip prepare --project homecore \
  --task "Adapter timeoutを検証" \
  --receiver codex-task-123 --force-full --json
```

## DB

初回接続時に`evidence_deliveries`と`receiver_evidence`を追加します。登録repositoryの
DBではなく、Philipの`WORKBENCH_HOME`だけが対象です。既存tableとfieldは削除・改名
しません。実地試験では一時的な`WORKBENCH_HOME`を使用してください。

## ロールバック

v1.1 packageをfull再インストールできます。v1.1はHermesの追加tableを参照せず、
既存project、snapshot、Context Pack、Proof Bundleはそのまま利用できます。
登録repository、Git、DB、外部API、実機をHermesが変更することはありません。
