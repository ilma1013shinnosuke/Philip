# Philip 作業規則

共通の`/Users/shinnosuke/.codex/AGENTS.md`と
`/Users/shinnosuke/chatGPT/projects/00_開発室/POLICY.md`に加え、以下を守る。

## 作業前

最初に`tsumu/README.md`を読み、作業に必要な運用・設計文書だけを追加確認する。

## 固有条件

- PhilipはSnapshot、Evidence、差分、秘密検査、限定テスト、測定を支援し、最終判断を代行しない。
- Evidenceの鮮度、反証、影響範囲、未解決事項を確認し、`sufficient`だけで安全と判定しない。
- DB、cache、Snapshot、Delivery、package、CLI/API互換、現役runtimeは高保証作業とする。
- Philip自身の変更をPhilipだけで検証しない。

## 検証

関連テストに加え、変更範囲に応じて全テスト、秘密・差分検査、clean-wheel、rollbackを確認する。
