import pytest

from evaluation import run_eval


def test_test_split_needs_confirmation():
    with pytest.raises(SystemExit, match="confirm-test"):
        run_eval.main(["--backend", "tesseract", "--split", "test"])


def test_hosted_needs_flag():
    with pytest.raises(PermissionError):
        run_eval.main(["--backend", "claude:claude-haiku-5-5", "--split", "val", "--max-docs", "1", "--yes"])


def test_every_gpu_backend_is_costed_and_gets_worker_concurrency():
    # regression: `ocr-gateway:` was missing, so runs silently used 2 client threads and reported $0 cost
    from evaluation.run_eval import SELFHOSTED_PREFIXES
    for spec in ("vllm:x", "paddle-pipeline:x", "ocr-gateway:x"):
        assert spec.startswith(SELFHOSTED_PREFIXES), spec
