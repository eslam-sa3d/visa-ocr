"""Shared test set-up.

In-process OCR jobs run on the service's own thread pool, so an upload returns before the job ends. Tests read the job
straight after the upload, so here the pool is replaced by one that runs the job at once, in the calling thread."""
import pytest


class _InlinePool:
    def submit(self, fn, *args, **kwargs):
        fn(*args, **kwargs)


@pytest.fixture(autouse=True)
def _inline_ocr_pool(monkeypatch):
    import app.main as main
    monkeypatch.setattr(main, "_ocr_pool", _InlinePool())


@pytest.fixture(autouse=True)
def _no_clarity_check(monkeypatch, request):
    """Most tests feed the pipeline a few placeholder bytes or a tiny blank picture with a stand-in reader. The clarity check
    would turn those away before the reader is reached, so it is off unless a test asks for it with @pytest.mark.clarity."""
    if "clarity" not in request.keywords:
        monkeypatch.setenv("IMAGE_QUALITY_CHECK", "0")


def pytest_configure(config):
    config.addinivalue_line("markers", "clarity: run with the image clarity check on")
    config.addinivalue_line("markers", "fastfirst: run with the quick first look by the pair on")
    config.addinivalue_line("markers", "real_langs: test the Tesseract language-pack check itself")
    config.addinivalue_line("markers", "mrz_only_scope: run with the default printed-field scope (Arab states only)")


@pytest.fixture(autouse=True)
def _no_fast_first(monkeypatch, request):
    """Tests of the "auto" order of readers were written for PaddleOCR reading first; the quick first look by the pair is
    tested on its own with @pytest.mark.fastfirst."""
    if "fastfirst" not in request.keywords:
        monkeypatch.setenv("OCR_FAST_FIRST_SECONDS", "0")


@pytest.fixture(autouse=True)
def _printed_fields_for_all(monkeypatch, request):
    """Tests of the printed-field reading use pages of every state; the default scope (Arab states only, others from their
    MRZ alone) is tested with @pytest.mark.mrz_only_scope."""
    if "mrz_only_scope" not in request.keywords:
        monkeypatch.setenv("PRINTED_FIELDS_SCOPE", "all")


@pytest.fixture(autouse=True)
def _fresh_audit_state():
    """Repeated security events are written once per window; each test starts with no window open and no failed write."""
    from app import audit
    audit._seen.clear()
    audit.write_failed = False
    yield
    audit.write_failed = False


@pytest.fixture(autouse=True)
def _one_reader_in_process(monkeypatch):
    """Tests stand in their own readers and read in the test process. The service would otherwise size itself to this
    machine and start reader processes of its own, which know nothing of a stand-in. Reader processes have their own test."""
    monkeypatch.setenv("READER_PROCESSES", "1")
    monkeypatch.setenv("WARM_UP", "0")


@pytest.fixture(autouse=True)
def _text_langs_installed(monkeypatch, request):
    """The readiness check needs Tesseract's ara and eng packs. A development machine may lack ara, so other tests see both
    as installed; the check itself is tested with @pytest.mark.real_langs."""
    import app.main as main
    main._lang_cache["at"] = 0.0
    if "real_langs" not in request.keywords:
        monkeypatch.setattr(main, "_missing_text_langs", lambda: [])
