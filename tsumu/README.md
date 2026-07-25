# つむ（Tsumu）

必要な情報だけを集めて文脈を紡ぐ、ローカル開発の小さな相棒です。Codex に
リポジトリ全体を渡さず、Mac 側で索引・差分・検査を行い、短い JSON だけを
返します。HomeCore や株式解析のリポジトリとは独立して動き、登録先には既定で
書き込みません。

v0.3では、Codexタスクごとの送信済み根拠をローカル台帳で記憶し、同じ内容を
再送しません。利用中のv0.2 DBは起動時に後方互換で拡張されます。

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
tsumu metrics report --project homecore --json
tsumu analysis graph --project homecore --snapshot 42 --json
tsumu analysis affected adapter.py --project homecore --snapshot 42 --json
tsumu analysis consistency --project homecore --snapshot 42 --json
tsumu logs summarize logs/collector.log --project homecore --json
tsumu homecore adapters --project homecore --json
tsumu homecore health --project homecore --json
tsumu stocks dataset status --project stocks --json
tsumu stocks backtest sma_crossover --project stocks --dataset data/prices.csv --json
```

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
利用中のv0.2から安全に切り替える手順は
[docs/UPGRADE_V03.md](docs/UPGRADE_V03.md)を参照してください。
