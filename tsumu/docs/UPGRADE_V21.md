# Philip v2.1 移行・ロールバック手順

v2.1はv2.0への加算であり、配布名、CLI名、既存保存先、既存の公開JSON schemaを
維持する。追加する`storage_maintenance_runs` tableは保守時の容量基準点と匿名化した
削除件数だけを保存し、会話、repository本文、秘密値、file pathを保存しない。

## 更新前

1. `philip --version`が`2.0.0`であることを確認する。
2. Philip状態DBとv2.0 wheelをrollback資材として保持する。
3. `philip storage inventory --json`を実行できない旧版では、状態DBを通常利用中で
   ないことだけ確認し、v2.1導入後の初回inventoryを基準点にする。

## clean installと確認

```bash
python3 -m venv /tmp/philip-v21-check
/tmp/philip-v21-check/bin/pip install \
  tsumu_dev_companion-2.1.0-py3-none-any.whl
/tmp/philip-v21-check/bin/philip --version
WORKBENCH_HOME=/path/to/copied-state \
  /tmp/philip-v21-check/bin/philip storage inventory --json
```

初回は`growth.status=baseline_unavailable`でも正常である。inventoryと`--dry-run`は
DBを作成・移行・更新しない。`--apply`または`--scheduled`だけが保守transactionと
匿名化した履歴を記録する。

## 保守の停止条件

- DB integrityが`ok`でない、必要table/columnがない場合は削除しない。
- 別の保守が動作中、または定期実行時のsystem loadが高い場合は削除しない。
- current、直近rollback、参照中snapshot、参照中deliveryは削除しない。
- blobの参照を証明できない場合は削除しない。
- `VACUUM`、repository索引、AI、network、外部送信は開始しない。

macOSの定期保守は、v2.1導入後に次の明示操作で登録する。24時間ごと、低優先度、
起動直後の実行なし、標準出力・標準エラーの蓄積なしで動作する。

```bash
philip storage schedule install --interval-hours 24 --json
philip storage schedule status --json
```

## v2.0へ戻す

```bash
python3 -m pip install --force-reinstall \
  tsumu_dev_companion-2.0.0-py3-none-any.whl
philip --version
```

v2.0は追加tableを無視するため、DBをdowngrade・削除しない。異常時は自動保守を止め、
保持した状態DBへ戻す。rollback確認ではv2.0から既存project状態を読めることを確認する。
定期保守を登録済みの場合は、v2.0へ戻す前に
`~/Library/LaunchAgents/com.philip.storage-maintenance.plist`を`launchctl bootout`し、
plistは復旧確認が終わるまで削除せず保持する。
