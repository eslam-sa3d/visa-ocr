# Running TrueZone on Windows and Linux

TrueZone runs in two ways on either system:

| Way | Linux | Windows | Use it for |
|---|---|---|---|
| The release image (container) | Docker or Podman, or OpenShift | Docker Desktop (WSL 2 back end) | Production, the pilot, every speed measurement |
| From source (Python 3.12) | Yes | Yes | Development and testing on a workstation |

Production servers run the release image on Linux. On Windows the same image runs unchanged in Docker Desktop, which
runs Linux containers in a light virtual machine (WSL 2). On a Windows or Linux PC with an Intel or AMD processor nothing
is emulated, so it runs at full speed. The build Mac (Apple processor) emulates the image and is two to three times slower.

Every change is proven on all three systems by CI (`.github/workflows/ci.yml`): job `portable` installs the service from
source on Windows, Linux and macOS, runs the whole test suite and has the running service answer uploads of generated
passports, visas and ID cards, every one within 20 s. Job `image-timing` builds the release image on an x86-64 Linux
machine and holds it to 2 CPU / 4 GB and to 4 CPU / 8 GB; every upload must be answered within 20 s. Its first run
(8 Dec 2026): at 2 CPU / 4 GB, 2 readers, 2 clients, 12 of 12 within 20 s, median 5.2 s, slowest 6.3 s; at 4 CPU / 8 GB,
4 readers, 4 clients, 24 of 24 within 20 s, median 8.2 s, slowest 16.0 s (generated documents; `docs/SERVER_SIZING.md`).

From source, 8 Dec 2026 (commit 6b0998d, GitHub-hosted machines with 4 cores and 16 GB, generated documents, 20 s limit):

| System | Tests | Readers | 1 client: median, slowest | 2 clients: within 20 s, median, slowest |
|---|---|---|---|---|
| Windows Server 2022 | 714 passed, 36 skipped (Linux-only behaviour) | 4 | 4.6 s, 5.6 s | 12 of 12, 5.8 s, 7.9 s |
| Ubuntu 24.04 | 728 passed, 22 skipped | 4 | 3.3 s, 4.2 s | 12 of 12, 3.8 s, 5.0 s |

The tests skipped on Windows check Linux-only behaviour: POSIX file modes, a clamd Unix socket, the container start
script and the bash training script.

## 1. The release image

### Linux (bash)

```bash
docker load -i visa-ocr-2.1.1.tar
docker run -d --name truezone --cpus 4 --memory 8g -p 8443:8443 \
  --env-file visa-ocr.env -v /srv/truezone/data:/data visa-ocr:2.1.1
curl -sk https://localhost:8443/readyz
```

Podman takes the same commands (`podman load`, `podman run`). OpenShift uses the manifests in `deploy/openshift`.

### Windows (PowerShell)

Install Docker Desktop and keep its default WSL 2 back end. Under Settings, Resources, give it at least the CPUs and
memory of the server size you are testing (4 CPUs and 8 GB for the larger one).

```powershell
docker load -i visa-ocr-2.1.1.tar
docker run -d --name truezone --cpus 4 --memory 8g -p 8443:8443 `
  --env-file visa-ocr.env -v C:\truezone\data:/data visa-ocr:2.1.1
curl.exe -sk https://localhost:8443/readyz
```

- Use `curl.exe`, not `curl`: in Windows PowerShell 5, `curl` is another command.
- A line ends with a backtick (`` ` ``) to continue, not a backslash.
- For a test without TLS certificates, use `-e PRODUCTION=0 -e ALLOW_ANONYMOUS=1` instead of the env file. Never on a
  shared machine.

The service is ready when `/readyz` answers `"status":"ready"`. Sent with a key that may list models (role `admin` or `full`),
it also gives the number of readers (one per CPU it is given, each counted at 1.6 GB plus 0.6 GB for the service); without a
key it gives the status alone. The first start loads every model and can take a minute or two.

### Timing the image on your machine

The same on both systems (the Python tools need `pip install requests`):

```
python tools/capacity_test.py --url https://localhost:8443 --insecure --images scenarios/images --levels 1,2,4 --deadline 20 --require-all
```

`--require-all` ends with an error unless every upload was answered within 20 s. Run it with your own consented test
documents in `--images` for figures on real photos.

## 2. From source

### Linux

```bash
sudo apt-get install -y tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng     # Fedora/RHEL: dnf install tesseract tesseract-langpack-ara
python3.12 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
python tools/fetch_models.py                    # once, on a machine with internet; copy models/ to an offline machine
PRODUCTION=0 ALLOW_ANONYMOUS=1 uvicorn app.main:app --port 8000
```

### Windows (PowerShell)

1. Install Python 3.12 (64-bit) from python.org, with "Add python.exe to PATH".
2. Install Tesseract: `winget install UB-Mannheim.TesseractOCR`, or `choco install tesseract`. Put
   `ara.traineddata` (from the tesseract-ocr tessdata_fast repository) in `C:\Program Files\Tesseract-OCR\tessdata`, and
   add `C:\Program Files\Tesseract-OCR` to PATH. `tesseract --list-langs` must show `ara` and `eng`.
3. In the project folder:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python tools\fetch_models.py
$env:PRODUCTION="0"; $env:ALLOW_ANONYMOUS="1"
python -m uvicorn app.main:app --port 8000
```

If PowerShell refuses to run `Activate.ps1`, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.

Open http://127.0.0.1:8000/ui for the test page. `python -m pytest -q` runs the tests (the PostgreSQL tests are skipped
unless `TEST_DATABASE_URL` is set).

What differs on Windows, all handled by the service: it reads the machine's memory through Windows (there is no
`/proc` or cgroup there) to decide the number of readers; the model manifest is locked with a Windows file lock; file
permissions are the folder's (POSIX modes such as 0600 do not apply); text files are always read and written as UTF-8,
whatever the Windows code page.

## 3. The shell scripts

`tools/build_release.sh`, `tools/make_handover.sh` and the smoke tests are bash scripts for the release build, which is
done on the build machine (Linux or macOS). On Windows, run them in WSL 2 (Ubuntu) with Docker Desktop's WSL integration
on; they are not needed to run or test the service. `tools/offline_selftest.sh` and `docker-entrypoint.sh` run on the
Linux server and inside the image.
