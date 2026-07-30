# Philip v2.0 移行・ロールバック手順

v2.0はv1.5への加算であり、配布名`tsumu-dev-companion`、正式CLI`philip`、
互換CLI`tsumu`・`workbench`、既存の保存先を維持する。差分インストールは行わず、
高保証gateを通過したfull wheelを使用する。

## 変更境界

- Savingsの責務分離、Task Contract、reuse、handoff、portfolio、
  development controlを追加する。
- `reuse_results` tableをPhilipのlocal DBへ加算する。
- 既存table、column、project登録、snapshot、Evidence、Deliveryを削除・変換しない。
- AI、network、外部service、repositoryへの書込みは自動開始しない。

## 更新前

1. `WORKBENCH_HOME`を確認し、対象がPhilipのlocal stateだけであることを確認する。
2. 現行version、wheelのSHA-256、作成元commitを記録する。
3. local DBの整合性をread-onlyで確認し、通常のbackup方針に従って復元点を確保する。
4. networkを使わない一時環境でv2 wheelを先に検証する。

## 隔離検証

```bash
python3 -m venv /temporary/path/philip-v2-check
/temporary/path/philip-v2-check/bin/pip install --no-deps \
  tsumu_dev_companion-2.0.0-py3-none-any.whl
/temporary/path/philip-v2-check/bin/philip --version
/temporary/path/philip-v2-check/bin/tsumu --version
```

両入口が`2.0.0`を返し、全module import、既存schema読取、旧データ互換、
秘密非表示、read-only境界を確認する。実地確認は空の一時`WORKBENCH_HOME`と
秘密を含まないfixture repositoryを使用する。sanctumでの詳細は
`SANCTUM_VALIDATION.md`に従う。

## ロールバック

異常時は外部送信やDB修復を開始せず、現行stateを保持してv1.5の検証済みfull wheelを
再インストールする。v1.5はv2が加算した`reuse_results`を参照しないため、tableを
削除する必要はない。

ロールバック後は`philip --version`と`tsumu --version`、既存project status、
snapshot、Evidence、Deliveryのread-only確認を行う。DB整合性または旧データ読取に
失敗した場合は自動修復せず、更新前の復元点を保持して停止する。

## 公開停止条件

wheel hashまたは作成元commitの不一致、秘密露出、既存data変更、network要求、
管理者権限要求、schema破損、互換CLI不一致、rollback確認失敗があれば公開しない。
commit、push、release、deployment、現役runtime更新はそれぞれ明示承認後に行う。
