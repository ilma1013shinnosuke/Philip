from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from local_workbench.runner import quality


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("sandbox-exec") and shutil.which("npm"),
    "macOS sandbox and npm required",
)
class IsolatedRunnerTests(unittest.TestCase):
    def test_runs_in_disposable_copy_without_touching_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            (repo / "package.json").write_text(
                json.dumps({
                    "name": "isolated-test",
                    "version": "1.0.0",
                    "scripts": {
                        "test": "node -e \"require('fs').writeFileSync('generated.txt','ok')\""
                    },
                }),
                encoding="utf-8",
            )
            planned = quality(repo, False)
            self.assertFalse(planned["executed"])
            result = quality(repo, True)
            self.assertTrue(result["executed"])
            self.assertTrue(result["passed"], result)
            self.assertFalse((repo / "generated.txt").exists())
            self.assertTrue(result["isolation"]["disposable_copy_deleted"])

    def test_network_is_denied(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            script = (
                "const s=require('net').connect(80,'1.1.1.1');"
                "s.on('error',e=>process.exit(e.code==='EPERM'?0:1));"
                "setTimeout(()=>process.exit(2),1000)"
            )
            (repo / "package.json").write_text(
                json.dumps({
                    "name": "network-denial-test", "version": "1.0.0",
                    "scripts": {"test": f'node -e "{script}"'},
                }),
                encoding="utf-8",
            )
            result = quality(repo, True)
            self.assertTrue(result["passed"], result)


if __name__ == "__main__":
    unittest.main()
