# Philip v3.0.0

v3.0.0は、匿名scalarの集計と決定的なadvisory推薦をshadow modeで利用する版である。
推薦はtaskを実行せず、承認を付与せず、外部状態を変更しない。feature flagは初期OFFである。

## 含むもの

- 最大1000件の匿名観測と、token、時間、品質、手戻り、不具合、承認負担の集計
- 完全schema、不変条件、有限値、改変検知を通過した観測だけを使う決定的推薦
- 標準入力専用の`python -m local_workbench.v3_shadow`
- 20件・30%以上・品質と負担非悪化を測る、将来の自動route選択gate

## 含まないもの

- task本文、task ID、path、秘密の入力・出力
- DB、schema、cache、network、外部書込み
- task実行、AI起動、承認代行、自動route選択
- v2.1の既存CLI・API・保存形式の変更

## clean install

```bash
python3 -m venv /tmp/philip-v30-check
/tmp/philip-v30-check/bin/pip install --no-index \
  tsumu_dev_companion-3.0.0-py3-none-any.whl
/tmp/philip-v30-check/bin/philip --version
PYTHONPATH= /tmp/philip-v30-check/bin/python -m local_workbench.v3_shadow \
  < anonymous-shadow-input.json
```

## rollback

v3はDB、schema、cacheへ書き込まないためdata migrationはない。feature flagは初期OFFのまま
停止し、保持した`tsumu_dev_companion-2.1.0-py3-none-any.whl`を`--no-index`で再導入する。
既存DBは変更・削除せず、v2.1の通常確認を行う。

## Release記録

- `status`: released
- `released_at`: 2026-07-31
- `commit`: `b7374ff956c2a70dc9fe6857dc5596e8aebde5f3`
- `tag`: `v3.0.0`
- Mac実行版: 3.0.0へ更新し、advisory-only shadow smokeに合格

## Release gate

- version、wheel名、metadata：3.0.0で一致
- v3・packaging局所22件、全体230件：合格
- 決定的wheel、networkなしclean install、全46 module import、CLI version、shadow smoke：合格
- 匿名fixture 20件・40%削減：集計成功。synthetic由来、自動route、task実行は無効
- wheel SHA-256：`1af18ddd6edda1140e5fe45c0e238582ce2f0ad5dfbe117e74ad38b6510ef7fd`
- 秘密候補scan、差分検査：合格。build・clean install・shadow smokeは外部通信なし
- `main`と`v3.0.0` tagを公開し、remote参照を確認済み
