"""Offline document OCR service for the Visa Portal."""

import os as _os

# Tesseract (built with OpenMP, as in Debian and Ubuntu) starts one thread per core it can see for every call. Its calls here
# are small (one MRZ strip or line at a time) and several run at once, so those threads only compete with each other and
# with the other readers: on a node with many cores and a pod limited to two, every call oversubscribes the CPU limit. One
# thread per call is the fastest set-up for this work. OMP_THREAD_LIMIT set by the operator still wins.
_os.environ.setdefault("OMP_THREAD_LIMIT", "1")
