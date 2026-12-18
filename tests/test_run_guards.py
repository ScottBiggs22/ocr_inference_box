import pytest

from evaluation import run_eval


def test_test_split_needs_confirmation():
    with pytest.raises(SystemExit, match="confirm-test"):
        run_eval.main(["--backend", "tesseract", "--split", "test"])


def test_hosted_needs_flag():
    with pytest.raises(PermissionError):
        run_eval.main(["--backend", "claude:claude-haiku-5-5", "--split", "val", "--max-docs", "1", "--yes"])
