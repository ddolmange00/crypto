from pathlib import Path


LEVELS_ROOT = Path("00_auto_trade/src/auto_trade/levels")


def test_levels_package_does_not_read_environment_directly():
    offenders = []
    for path in LEVELS_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "os.getenv" in text or "os.environ" in text:
            offenders.append(str(path))
    assert offenders == []


def test_levels_package_has_no_broad_exception_pass():
    offenders = []
    for path in LEVELS_ROOT.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "except Exception" in text and "pass" in text:
            offenders.append(str(path))
    assert offenders == []
