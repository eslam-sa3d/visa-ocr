# Server sizing

What hardware a given number of users needs, for build 1.0.0 with the production readers (PaddleOCR first, then the
Tesseract and RapidOCR pair).

These are planning figures from load tests on a 2-core test machine with generated documents (24 Nov 2026). Nothing here
has been measured on the target servers, with real photos, or with a graphics card. Run `tools/load_test.py` on the real
servers before buying to the last core.

## 1. How the service uses a server

- **It sizes itself.** At start-up the service reads the processor and memory limits of its container and starts one
  reader for each core, as long as each has 1.6 GB of memory after 0.6 GB kept for the service (`READER_MEMORY_GB`).
  So 2 CPU / 4 GB starts 2 readers and 4 CPU / 8 GB starts 4: the service uses every core of the specified servers and
  sets no lower limit of its own. `GET /readyz` shows the number to a key that may list models (role `admin` or `full`). `READER_PROCESSES` forces a number.
- **A reader reads one document at a time.** Each reader is a separate process with its own copy of the models.
- **Cores decide capacity, not memory.** A reader uses about 1 GB at rest and up to 1.6 GB while reading (peak 1.58 GB measured on 8 Dec 2026 over 16 documents, largest 12 MP photos).
- **Uploads beyond capacity wait.** 32 uploads may wait for each reader (`MAX_PENDING_JOBS`); beyond that the service
  answers "busy, try again shortly" (HTTP 503).
- **An unusable photo never enters the queue.** It is refused on the upload call itself.

## 2. Measured

One container on 2 cores, mixed generated documents (passports, phone photos of passports, iqama cards, ID cards):

| Set-up | Clients at once | Documents per minute | Median wait | 95 in 100 within |
|---|---|---|---|---|
| 2 readers, build as shipped | 1 | 16.6 | 3.5 s | 6.4 s |
| | 4 | 34.2 | 7.1 s | 9.2 s |
| | 16 | 33.1 | 27.5 s | 30.6 s |
| 1 reader limited to 1 core and 2 GB (before the one-language reading) | 1 | 8.2 | 6.2 s | 17.3 s |
| | 16 | 7.7 | 116.2 s | 130.8 s |

- **About 17 documents a minute for each core**, flat under load: more clients only lengthen the queue.
- **Memory:** 0.6 GB for the service itself and about 1.05 GB for each reader after the test; a single reader held to 2 GB
  peaked at 1.6 GB.
- **Shared queue:** two service instances on one PostgreSQL database read 32 of 32 uploads sent to the first and asked for
  at the second.
- **Real photos are slower.** On a MacBook Pro, 432 real photos took a median of 8.3 seconds each before these changes,
  against about 3.5 seconds for generated documents here. Until real photos are timed on the target servers, plan with half
  the figures above: **about 8 documents a minute for each core**.

### Real passports (7 Dec 2026, version 2.1.0)

230 real passport photos (96 Tunisian, the rest mostly French and British), read one after another on a 15-core MacBook
Pro: median **8.7 s**, 3 in 4 within 11.2 s, 90 in 100 within 16.1 s, slowest 27.1 s. On a server where each reader has
about one core, plan on about the same per passport (the Intel processors' faster instructions for PaddleOCR roughly make
up for the single core): **about 7 documents a minute for each core**, close to the planning figure of 8 below. Time them
on the target servers with `tools/speed_check.py` and `tools/load_test.py` before the final order.

### The release image on a real x86-64 Linux machine (8 Dec 2026, version 2.1.2)

The full release image on a GitHub-hosted Linux machine (4 x86-64 vCPUs, 16 GB, no emulation; CI job `image-timing`),
held to each server size, 111 generated documents, 20 s answer limit. The test client runs on the same machine, so the
4-client level shares the 4 CPUs with it.

| Container | Readers | Clients | Read within 20 s | Median | 95% within | Slowest | Documents a minute | Memory used |
|---|---|---|---|---|---|---|---|---|
| 2 CPU / 4 GB | 2 | 1 | 6 of 6 | 4.3 s | 5.1 s | 5.5 s | 13.7 | 1.1 GB |
| 2 CPU / 4 GB | 2 | 2 | 12 of 12 | 5.2 s | 6.1 s | 6.3 s | 23.3 | |
| 4 CPU / 8 GB | 4 | 1 | 6 of 6 | 4.2 s | 5.1 s | 5.6 s | 13.7 | 1.9 GB |
| 4 CPU / 8 GB | 4 | 2 | 12 of 12 | 5.1 s | 6.0 s | 6.2 s | 23.8 | |
| 4 CPU / 8 GB | 4 | 4 | 24 of 24 | 8.2 s | 13.2 s | 16.0 s | 25.7 | |

No upload was busy or late. Real photos take longer than generated documents; time them on the target servers.

### The release image at 2 and 4 CPUs on the build Mac (8 Dec 2026, version 2.1.1)

The image in a container limited to 2 CPUs / 4 GB and to 4 CPUs / 8 GB, on the build Mac under emulation (slower than a
real server), 111 generated documents, 20 s answer limit (`tools/capacity_test.py --levels 1,2,4 --deadline 20`):

| Container | Readers | Clients | Read within 20 s | Median | Slowest | Documents a minute | CPU used |
|---|---|---|---|---|---|---|---|
| 2 CPU / 4 GB | 2 | 1 | 6 of 6 | 5.5 s | 5.8 s | 11.1 | |
| 2 CPU / 4 GB | 2 | 2 | 12 of 12 | 6.1 s | 8.0 s | 18.4 | |
| 4 CPU / 8 GB | 4 | 1 | 6 of 6 | 5.4 s | 5.7 s | 11.3 | about 100% |
| 4 CPU / 8 GB | 4 | 2 | 12 of 12 | 5.6 s | 6.7 s | 20.4 | about 200% |
| 4 CPU / 8 GB | 4 | 4 | 24 of 24 | 6.7 s | 10.8 s | 31.4 | about 400% |

No upload was answered busy and none timed out. The service uses every core it is given and sets no lower limit of its
own; memory stayed at about 3.3 GB with 4 readers loaded. Time the image on the target servers before the final order.

## 3. The sizing rule

Hardware follows uploads per second at peak, not the number of users signed in.

```
documents a minute needed = users x documents per user per minute
cores to provide          = documents a minute needed / (documents a minute per core x 0.6)
memory                    = cores x 1.6 GB, plus 0.6 GB for each container (2 CPU / 4 GB and 4 CPU / 8 GB both fit)
```

The 0.6 keeps the readers about 60% busy, so an upload rarely waits for more than the read in front of it.

## 4. Cores for a number of concurrent users

| Use | Documents per user per minute | 500 users | 1,000 users | 2,000 users |
|---|---|---|---|---|
| At 17 a minute per core (generated documents, as measured) | | | | |
| Typical: 2 documents in a 10-minute session | 0.2 | 10 | 20 | 40 |
| Busy: 1 document every 2 minutes | 0.5 | 25 | 50 | 99 |
| Heavy: 1 document every minute | 1.0 | 50 | 99 | 197 |
| At 8 a minute per core (planning figure for real photos) | | | | |
| Typical | 0.2 | 21 | 42 | 84 |
| Busy | 0.5 | 53 | 105 | 209 |
| Heavy | 1.0 | 105 | 209 | 417 |

A burst is absorbed by the queue. If every user uploads in the same moment, the last one waits for the queue to clear:
users divided by the documents a minute of all cores together.

## 5. What a given server carries

Concurrent users served at about the single-read time, for 24 cores (for example 4 containers of 6 cores and 18 GB):

| Use | At 17 a minute per core | At 8 a minute per core |
|---|---|---|
| Typical | about 1,220 | about 575 |
| Busy | about 490 | about 230 |
| Heavy | about 245 | about 115 |

## 6. Layout for more than one server

| Role | Notes |
|---|---|
| Service containers | As many as the cores require. Each sizes itself to its own limits |
| PostgreSQL | One primary and one standby. Set `DATABASE_URL` on every container so they share one queue |
| Load balancer | TLS, health check on `/readyz`. Any container answers for any job |
| Training machine | Only for retraining; can be offline. See `docs/MODEL_TRAINING.md` |

## 7. What shortens a read

| Change | Effect | State |
|---|---|---|
| Portal sends `doc_type_hint` | Skips the search for an MRZ on Gulf cards and iqamas | Portal change |
| One-language reading (`PADDLE_ONE_LANGUAGE`) | Reading step about 58% less processor time on 22 real photos, no reading changed | On by default |
| Time limit on the second card reading (`OCR_SECOND_CARD_SECONDS`) | Up to about 3 seconds less on cards with a missing field | On by default |
| Readers loaded at start-up (`WARM_UP`) | The first upload does not wait for the models | On by default |
| Graphics card for the main reader | Not measured | Open |

## 7a. Storage for 150 million scans a year (compliance review A.1)

The service keeps little: a job's images are deleted the moment it finishes, and the job itself (its sealed result) after
`JOB_TTL_MINUTES` (60). Storage is set by what is kept on purpose: the job table (internal: it holds each answer for
`Idempotency-Key` retries; callers never see a job) and the security log. Since 2.0.0 no upload is kept for training. Measured: a finished result is 2 to 3 KB of JSON (generated passport, visa and card, 29 Nov 2026); sealed
and with the row, plan 6 KB. Real phone photos arrive at 0.5 to 1.5 MB after the service shrinks them.

| What | How it grows | At 150 million a year (4.8 a second on average) |
|---|---|---|
| Job table (PostgreSQL) | jobs of the last hour x 6 KB | about 100 MB on average; about 1 GB at a peak of 10 times the average; plan 10 GB with indexes, WAL and room |
| Images waiting in the queue | `MAX_PENDING_JOBS` x pages per job x 1.5 MB | about 300 MB with the default queue of 192; size the volume for the queue the cluster runs with |
| Security log (`AUDIT_LOG_FILE`, to the log platform) | about 2 events of 300 bytes per scan | about 250 MB a day, 90 GB a year; kept as long as the security policy says |
| Training images | none since 2.0.0 (the API keeps no upload for training) | 0; data saved by an earlier version is deleted after `TRAINING_RETENTION_DAYS` (30) |
| Models in the image | fixed | the OCR models plus 38 MB of face models and 5 MB of Tesseract data; registry space per release is the image size `tools/build_release.sh` reports |

PostgreSQL needs a primary and a standby with the same volume, and backups for the job table are not needed (jobs live an
hour). Figures to confirm with the cluster test.

## 8. Still to measure on the target servers

1. Seconds per read for a passport, a Gulf card and a residence permit, with real photos.
2. Documents a minute for one container at its real size, at rising client counts.
3. The same with all containers and the PostgreSQL queue.
4. Peak memory of a reader with large real photos.
