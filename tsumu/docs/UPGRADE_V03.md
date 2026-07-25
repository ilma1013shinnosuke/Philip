# v0.2からv0.3への安全な切替

現在利用中のつむを停止せず、まずv0.3を別仮想環境へインストールする。

```bash
cd /Users/shinnosuke/Documents/sumicore-tsumu-v03/tsumu
python3 -m venv .venv
.venv/bin/pip install .
.venv/bin/tsumu --version
```

切替前に、実行中のcontext buildやTask APIが完了したことを確認する。つむの
`WORKBENCH_HOME`をバックアップし、バックアップコピーを指定してv0.3の
`project status`と`context build --session-id migration-check`を検証する。
v0.3は既存テーブルを変更せず、session用テーブルを追加する。

本番切替では実行バイナリだけをv0.3へ変更し、既存repositoryは変更しない。
問題があれば旧v0.2バイナリと切替前DBバックアップへ戻す。v0.2は追加された
sessionテーブルを参照しないため、DBを戻さず旧バイナリだけへ戻すこともできるが、
厳密な復元にはDBバックアップも戻す。

v0.3の継続タスク例:

```bash
tsumu context build --project homecore --query "adapter timeout" \
  --session-id codex-task-123 --adaptive-budget --json
tsumu session status codex-task-123 --project homecore --json
```

切替は自動実行しない。利用中プロセスがないこととバックアップを人間が確認してから
行う。
