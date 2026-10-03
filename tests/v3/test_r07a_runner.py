"""Runner orchestration only: fake executables in owned scratch, no market/store replay."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASH = shutil.which("bash")
GIT_BASH = Path("C:/Program Files/Git/bin/bash.exe")
if GIT_BASH.is_file():
    BASH = str(GIT_BASH)


@unittest.skipUnless(BASH, "bash unavailable")
class GridRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        scratch = ROOT / "pipeline/results/.scratch_i39"
        scratch.mkdir(exist_ok=True)
        self.scratch = scratch
        self.temp = tempfile.TemporaryDirectory(prefix="runner_", dir=scratch)
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()
        if self.scratch.exists() and not any(self.scratch.iterdir()):
            self.scratch.rmdir()

    def invoke(self, body: str, *rows: str) -> subprocess.CompletedProcess[str]:
        binary = self.work / "fixture.sh"
        binary.write_text("#!/usr/bin/env bash\nset -eu\n" + body, encoding="utf-8", newline="\n")
        subprocess.run([BASH, "-c", 'chmod +x "$1"', "fixture", binary.as_posix()], check=True)
        return subprocess.run(
            [BASH, "scripts/research/r07a_grid_run.sh", *(rows or ("1", "1", "2")),
             (self.work / "out").as_posix(), binary.as_posix()],
            cwd=ROOT, text=True, capture_output=True, timeout=30, check=False,
        )

    def test_child_failure_survives_logging_and_wait(self) -> None:
        result = self.invoke("exit 7\n")
        self.assertEqual(result.returncode, 7, result.stderr)
        progress = next((self.work / "out").glob("build_*/progress.log"))
        rows = progress.read_text().splitlines()
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(row.endswith("rc=7") for row in rows))

    def test_existing_summary_is_sent_to_rust_for_identity_validation(self) -> None:
        body = r'''out=''
resume=0
while (( $# )); do
  case "$1" in
    --out) out=$2; shift 2 ;;
    --resume) resume=1; shift ;;
    *) shift ;;
  esac
done
(( resume == 1 )) || exit 6
if [[ -f "$out" ]]; then exit 9; fi
printf '%s\n' '{"schema":"crypto.v3.kernel_replay.summary.v1"}' > "$out"
'''
        first = self.invoke(body)
        self.assertEqual(first.returncode, 0, first.stderr)
        second = self.invoke(body)
        self.assertEqual(second.returncode, 9, second.stderr)

    def test_invalid_grid_is_refused_before_outputs(self) -> None:
        result = self.invoke("exit 0\n", "1", "39", "2")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((self.work / "out").exists())


if __name__ == "__main__":
    unittest.main()
