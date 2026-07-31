# Philip

Snapshot、Evidence、差分、限定検査、再利用、handoffを支援する開発補助ツールです。
最終判断を代行せず、各projectの通常運転にも依存させません。

## 現在地

- v3.0.0。匿名集計とadvisory推薦を、実行不可のshadow modeで利用可能。
- MacのPython 3.13へ導入済み。
- Task Contract、reuse、handoff、controlを必要時に利用可能。
- v3のfeature flagは初期OFF。自動route選択は実測gateと将来の人間判断まで無効。
- Philip自身の変更はPhilipだけで最終検証しない。

## 利用判断

- 小さく明白な変更はPhilipなしで進める。
- 探索、複数ファイル、Evidence共有が有効なら標準経路で使う。
- DB、認証、権限、削除、外部API、実機、金融・安全計算では高保証経路を使う。
- 同条件の成功結果はreuseし、Evidenceを重複取得しない。

## 安全境界

- 登録repositoryをread-onlyで扱う。
- 秘密、DB、Rawを通常Evidenceへ含めない。
- 品質検査は承認後の隔離コピーとnetwork拒否環境に限定する。
- `sufficient`だけで安全と判断せず、鮮度、反証、未解決を確認する。

## v3匿名shadow

task本文、ID、path、秘密を除いた匿名scalar JSONだけを標準入力から渡す。
結果は集計、readiness、advisory推薦だけで、DB保存、network、task実行は行わない。

```bash
python3 -m local_workbench.v3_shadow < anonymous-shadow-input.json
```

入力schemaと安全境界は[docs/V3_READINESS.md](docs/V3_READINESS.md)を参照する。

## 文書案内

- 運用規則: [docs/OPERATIONS.md](docs/OPERATIONS.md)
- 設計: [docs/DESIGN.md](docs/DESIGN.md)
- v2統合状態: [docs/V2_INTEGRATION_READINESS.md](docs/V2_INTEGRATION_READINESS.md)
- Release・rollback: [v3.0](docs/RELEASE_V3.md)、[v2.1](docs/UPGRADE_V21.md)
- 変更履歴: [CHANGELOG.md](CHANGELOG.md)
- Roadmap: [docs/ROADMAP_V2_V3.md](docs/ROADMAP_V2_V3.md)
- v3 scope・将来自動化gate: [docs/V3_READINESS.md](docs/V3_READINESS.md)
- AI開発手順の旧正本: [docs/AI_DEVELOPMENT_PLAYBOOK.md](docs/AI_DEVELOPMENT_PLAYBOOK.md)
- CLI・API詳細: [USAGE_REFERENCE.md](USAGE_REFERENCE.md)
