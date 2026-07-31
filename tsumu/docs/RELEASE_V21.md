# Philip v2.1.0

Philip v2.1は、ローカル管理領域の増加を安全に監視・整理するストレージ保守版である。

- DB、WAL、snapshot、content blob、reuse cacheのread-only inventory
- 500MB目安の通常・警告・超過判定と前回基準点からの増加量
- dry-run、明示実行、低負荷scheduled実行の分離
- 24時間間隔を既定とするmacOS launchd scheduleの明示install/status
- 期限切れdelivery、30日超cache、未参照snapshot/blobの限定削除
- current、rollback、Evidence参照の保護、single-flight、transaction rollback
- AI、repository索引、network、外部送信、`VACUUM`を開始しない保守境界

更新とrollbackは`docs/UPGRADE_V21.md`を参照する。

## 公開gate

- 全test：209件成功
- 秘密検査：成功（critical 0、秘密値出力なし）
- 差分検査：成功
- clean wheel：`tsumu_dev_companion-2.1.0-py3-none-any.whl`
- wheel SHA-256：`9f98e31f4291fb6ee1530ff2e7feb038974454f1cd1ff10bcfe0faa17b43b9fe`
- networkなしclean install、全41 module import、正式・互換CLI smoke：成功
- inventory、dry-run、schedule status、dummy secret非露出：成功
- v2.1追加tableを含むstateのv2.0読取rollback：成功
- sanctum：今回の開発・検証・配布では未使用
