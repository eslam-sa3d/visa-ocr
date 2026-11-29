"""Settings that the production start-up check needs since the OpenShift review, for tests that expect a clean bill."""
from app import signing


def safe_production(monkeypatch, tmp_path) -> str:
    """One host (SINGLE_HOST=1) and a model verification key. Returns the public key file."""
    key, _, pub = signing.new_pair()
    path = tmp_path / "manifest.pub"
    path.write_bytes(pub)
    monkeypatch.setenv("SINGLE_HOST", "1")
    monkeypatch.setenv("MANIFEST_PUBLIC_KEY_FILE", str(path))
    return str(path)
