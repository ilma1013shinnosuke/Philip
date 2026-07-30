# v1.7 代替調査

## 結論

Task Contractと代替比較は、既存の`advisory.py`、`risk.py`、
`task_classification.py`とPython標準ライブラリを再利用する。新しいruntime依存、
外部workflow service、独自DB tableは追加しない。

## 比較

| 候補 | 適合性 | license・安全・保守 | 容量・依存・移行 | 判定 |
|---|---|---|---|---|
| 既存Philip共通部品 | 高い | repository内の既存方針を継承 | 追加0、移行小 | 採用 |
| Python `dataclasses` / `json` | 高い | 標準ライブラリ | 追加0 | 必要箇所だけ採用 |
| Pydantic | 高い | 外部validation依存 | wheelと依存が増える | 保留 |
| `jsonschema` | 中 | schema検証に強い外部依存 | 現段階の短い固定schemaには過大 | 保留 |
| Prefect等workflow engine | 低い | 運用面が増える | 既存Task Coordinatorと重複 | 不採用 |
| 設定変更のみ | 低い | 実装不要 | 決定的な契約生成・比較を満たさない | 不採用 |

参照：

- https://docs.python.org/3/library/dataclasses.html
- https://docs.python.org/3/library/json.html
- https://docs.pydantic.dev/
- https://python-jsonschema.readthedocs.io/

## 初期境界

`task_contract.py`は入力を決定的に正規化し、risk・route・検証範囲を既存分類器から
組み立てる。代替情報が未提示なら新規実装を許可せず、適合性、license、安全性、
保守状況、容量、依存数、移行riskが揃った候補だけを比較する。実行、承認、外部調査、
AI起動は行わない。
