# Philip 共通開発運用標準 v1.0

> status: legacy-reference。Philip固有の判断履歴として保持します。共通実行規則は
> `/Users/shinnosuke/.codex/AGENTS.md`と`00_開発室/POLICY.md`を正本とします。

`standard_version: 1.0`。本書のPhilip固有条件だけを詳細参照とする。日々の依頼に同じ詳細を再送しない。ユーザー個別指示、明示承認、法令・安全要件は優先する。

## 1. 評価優先順位

優先順位は、品質と見落とし防止、完了時間、全AIの実測トークン、往復・追加取得・手戻り、Mac負荷の順とする。上位を悪化させ、下位だけを改善する方式は禁止する。

## 2. 作業単位とTask Contract

一つの目的と検証可能な完了条件を一作業とする。01から02への毎晩の最小指示は、原則として`作業ID`、`完了条件`、`承認ID`の三群だけである。01はこれを、目的、変更範囲、変更禁止範囲、不変条件、危険度、承認済み操作と期限、検証方法、担当モデル、所有ファイル、Evidence経路へ補完する。目的または完了条件が変われば新しい作業とする。

## 3. 三経路

- **直接**: 対象、修正、testが既知で、小さく可逆、低risk。Philipなしで最軽量担当が行う。
- **標準**: 探索、複数ファイル、継続、Evidence共有が有効。01がPhilipを一度prepareし、最軽量担当が実装し、01がdeltaと差分をreviewする。
- **高保証**: 設計、共有基盤、公開契約、security、認証、権限、DB、削除、外部API、実機、金融・安全計算、影響不明。Philip、高性能モデルの原典確認、全検証、必要時承認を使う。

迷えば一段安全側を選ぶ。

## 4. 役割とモデル

人間は価値、優先順位、高影響承認を担う。01は高性能モデルで契約、経路、risk、担当、最終reviewを担う。PhilipはSnapshot、Evidence、reference/delta、関連test計画、隔離検証、秘密検査、測定を担う。02とサブ担当は確定範囲だけを実装し、実装者は自己成果を最終承認しない。

- Luna非常に軽い: 置換、整形、明示文書、command、log整理。
- Luna軽い: sufficient根拠による局所実装、既知pattern、test追加。
- Terra中程度: 複数箇所統合、debug、partial解消。

## 5. Evidence gate

同一作業は原則として初回fullを1回、実装後deltaを1回とする。ACKは本文受信後に行い、referenceは受信済みbaseを持つ担当だけが使う。鮮度、明示ファイル、完了条件別の設計・実装・test、反証、影響範囲、unresolved、矛盾、omittedを確認し、`sufficient`を盲信しない。

`partial`はrecommended queryによる限定取得を1回だけ行う。それでも不足する場合はprepareを反復せず、01またはTerraが原典を確認する。`insufficient`、`stale`、重大矛盾では実装を開始しない。共通Evidenceはbase Delivery、reference、deltaを再利用し、担当ごとに再送・再解析しない。

## 6. 実装と並列

原則は実装1系統である。所有ファイルが分離し、統合込みでも短縮できる場合だけ書込みを2系統へ分ける。3系統目は読取、Evidence、検証準備だけを担う。統合担当は1人とし、同じfile、DB、共有状態の同時変更を禁止する。

担当へ渡すのはTask Contract、必要Fact ID、所有file、検証、停止条件だけとする。範囲外整理、test削除または弱体化、未承認操作は禁止する。

## 7. 検証

検証担当は1人とする。実装中は局所test、統合後は関連test、最終は既存必須gateを各1回だけ実行する。高risk、共有基盤、関連test不明では全testを実行する。コード変更には差分・秘密検査、振る舞い変更には回帰testを必須とする。

Themisの選択testは中間反復を減らすためのもので、最終gateを置換しない。Failure Fingerprintは圧縮用であり、必要時に原logを参照できる経路を残す。

## 8. 完了状態と通常報告

- **DONE**: 完了条件100%、必須検証100%、新規Critical/High未解決0、最新Snapshot/delta、秘密違反0、01の意味review完了。
- **READY_FOR_APPROVAL**: 安全な実装と検証が完了し、外部反映の承認待ち。
- **CHECKPOINTED**: 時間切れまたは担当切替で、成功済み検証と再開情報を保存。
- **BLOCKED**: 安全に継続できない。

未完成をDONEにしない。02から01への通常報告は、`変更差分`、`テスト結果`、`判断待ち`を基本とし、秘密値、長いログ、対象repository本文を含めない。

## 9. 不在運転

ユーザーが実際の離席意図で「行ってきます」「おやすみ」などを示し、既存Task Contractと承認済みREADY queueがある場合だけ発動する。引用や説明では発動しない。01は、critical path、他作業を解放する前提、短い独立作業、検証、文書・翌朝準備の順で進める。

停止した系統はcheckpointし、ほかの安全な作業を続ける。重い全test/buildはMac全体で原則1本とし、系統ごとに重複実行しない。READY queueが枯渇したら新機能を作らず停止する。将来時刻または定期実行にはAutomationだけを使う。

push、merge、release/deploy、DBまたは本番data、削除、依存更新、外部書込み、実機・LAN、認証・OS設定、現役runtime導入は未承認のまま実行しない。必要になった場合は、対象、理由、影響、rollback、検証、必要承認IDを一件に集約し、無関係な作業は止めない。ユーザーが「戻りました」「おはよう」などを示したら解除し、01がdelta、差分、受入条件を一括reviewする。

## 10. 測定と改善

失敗、再試行、救済を含め、品質、wall-clock、全Agentの実測token、往復・取得・手戻り、Mac負荷を記録する。取得不能な値は`null`とし、初回fullと継続reference/deltaを分離する。完了条件100%かつCritical/High見落とし0の方式だけを速度比較の対象にする。

比較可能な10件で中央値10%以上改善し、p90を10%以上悪化させず、実測tokenを15%以上削減した場合を暫定採用の目安とする。20件でroutingを更新する。重大見落としが1件でもあれば、該当する自動軽量経路を停止し原因を確認する。

## 11. Philip固有の高保証条件とACK

Philip自身の故障で検査が循環しないよう、直接検査経路を維持する。DB/schema、Snapshot、cache、Delivery Ledger、package互換、wheel、CLI/API入口、security、self-update、現役runtime導入は高保証経路であり、全test、秘密検査、差分検査、clean-wheelを必須とする。

反映後のACKでは、`standard_version`、`canonical_path`、Philip固有高保証条件、既存規則との衝突、検証結果、ACK可否を短く返す。
