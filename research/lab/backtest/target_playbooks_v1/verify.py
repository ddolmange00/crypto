"""Run the synthetic contract suite and save immutable verification evidence."""
import hashlib
import io
import json
import subprocess
import unittest
from datetime import datetime, timezone
from pathlib import Path


def main():
    folder = Path(__file__).resolve().parent
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out = folder / ('verification_' + stamp)
    out.mkdir(exist_ok=False)
    stream = io.StringIO()
    suite = unittest.defaultTestLoader.loadTestsFromName(__package__ + '.test_contracts')
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(suite)
    text = stream.getvalue()
    (out / 'tests.log').write_text(text, encoding='utf-8')
    report = {'grade': 'SYNTHETIC_CONTRACT_TEST_ONLY', 'timestamp_utc': stamp,
              'tests': result.testsRun, 'failures': len(result.failures),
              'errors': len(result.errors), 'passed': result.wasSuccessful(),
              'real_market_backtest_executed': False,
              'source_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in sorted(folder.glob('*.py'))}}
    root = next((p for p in folder.parents if (p / '.git').exists()), None)
    if root is not None:
        from .legacy_bridge import verify_reference_floor
        report['read_only_primitive_check'] = verify_reference_floor()
        for key, args in (('commit', ['rev-parse', 'HEAD']),
                          ('tracked_status', ['status', '--porcelain', '--untracked-files=no'])):
            proc = subprocess.run(['git', '-C', str(root), *args], capture_output=True, text=True, check=True)
            report[key] = proc.stdout.strip()
    (out / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(text)
    print('VERIFICATION ' + json.dumps(report, ensure_ascii=False))
    print('ARTIFACT_DIR ' + str(out))
    raise SystemExit(0 if result.wasSuccessful() else 1)


if __name__ == '__main__':
    main()
