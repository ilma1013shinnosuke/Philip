# 変更履歴

## 3.0.0 — 2026-07-31

- task本文、ID、path、秘密を受けない匿名観測coreを追加。
- 同じ集計から同じ根拠・反証・confidenceを返すadvisory推薦を追加。
- 標準入力専用のshadow validation runnerを追加。DB、cache、networkへ保存・送信しない。
- feature flagを初期OFFに固定し、task実行、承認付与、外部操作を常に禁止。
- 改変、偽造推薦、非有限値、合計overflow、1000件超をfail-closedで拒否。
- 20件、30%以上の削減、品質・負担非悪化等を将来の自動route選択gateとして維持。

## 2.1.0

- read-only inventoryと安全gate付きストレージ保守を追加。
