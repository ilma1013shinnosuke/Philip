# AI作業規則（Philip）

## 適用範囲
この文書は、Philipリポジトリ内で作業するAIに適用する短い入口である。

## 作業前に読む文書
1. `tsumu/docs/OPERATIONS.md` — Philip固有の恒久運用規則
2. `tsumu/docs/AI_DEVELOPMENT_PLAYBOOK.md` — 全プロジェクト共通の正式方針
3. `tsumu/docs/AI_DEVELOPMENT_PLAYBOOK_COMPACT.md` — AI実行用の要約
4. ユーザーの明示指示と当該Task Contract

`OPERATIONS.md`の「唯一の正本」は、Philip固有の運用規則についての正本を意味する。全プロジェクト共通の原則はAI Development Playbook正式版を正本とする。

## 優先順位
1. 安全、法令、本人の意思
2. その範囲内でのユーザーの明示指示
3. Philip固有の`OPERATIONS.md`
4. AI Development Playbook正式版
5. Compact版
6. 個別タスク上の推奨事項

矛盾がある場合は、独断で解釈せず停止して報告する。

## 必須動作
- 作業開始時にrepository root、branch、`git status --short`を確認する。
- 今回必要なEvidenceだけを読み、未確認事項を事実として扱わない。
- 変更は小さく、検証可能で、rollback可能な単位に限定する。
- 対象外の設計、DB、認証、権限、公開API、安全境界を無断変更しない。
- commit、push、release、deployment、外部書込み、実機操作は、明示的な承認がある場合だけ行う。
- 完了時は、変更、根拠、検証結果、未検証事項、残存リスク、rollbackを報告する。
- Philip自身の更新をPhilipだけの検査に依存させない。
