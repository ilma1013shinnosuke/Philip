# Philip v1.1.0 移行手順

PhilipはTsumu v0.4の後継です。対象repository、既存project登録、snapshot、
Context Pack、session台帳は維持されます。

## 更新

```bash
cd /absolute/path/to/philip
.venv/bin/pip install --force-reinstall .
.venv/bin/philip --version
.venv/bin/tsumu --version
```

両方が`1.1.0`を返せば更新完了です。正式入口は`philip`ですが、`tsumu`と
`workbench`も同じCLIへの互換入口として残ります。

既存の`WORKBENCH_HOME`をそのまま指定できます。初回接続時に、再構築可能な
Evidence HandleとProof Bundle用tableだけが追加されます。登録repositoryやそのDBは
変更しません。

差分patchによる更新はサポートしません。必ず上記の通常インストールでpackage全体を
入れ替えてください。v1.0.1のDBは維持されます。保存済みProof Bundleのpolicyが
`proof-policy-v1.0.1-final`以外の場合は、安全側に`proof_rebuild_required`となるため、
同じtaskで`philip proof build`を一度再実行します。古いBundleを推測で移行しないための
互換処理で、snapshotや登録projectを作り直す必要はありません。

```bash
export WORKBENCH_HOME="/previous/tsumu/state"
philip project status --project <name> --json
philip proof build --project <name> --task "確認したい内容" --json
```

## 安全確認

```bash
philip security scan --project <name> --json
philip context changed --project <name> --json
```

Proof Bundleが`partial`、`insufficient`、`stale_snapshot: true`の場合は、短い結果を
最終根拠にせずEvidenceを追加取得します。`frontier_review_required: true`の場合は
削減率より人間とCodexの最終確認を優先します。

v1.1のDelta Bundleはbase Bundleを取得できる同じ受取先でのみ使います。別チャットや
別エディタがbaseを持っているか確認できない場合は、`--base-bundle-id`を指定せずfull
Bundleを生成してください。比較条件が違う場合、Philip自身もfullへ戻ります。

## ロールバック

v1.0.1 packageをフル再インストールすれば旧CLIへ戻せます。v1.0が追加したtableはv0.4から
参照されず、既存tableのfieldを削除・改名していません。念のため切替前に
`WORKBENCH_HOME`を通常のバックアップ対象へ含めてください。

PhilipおよびTsumuは登録repositoryの削除、commit、push、DB変更、外部API、実機操作を
自動実行しません。
