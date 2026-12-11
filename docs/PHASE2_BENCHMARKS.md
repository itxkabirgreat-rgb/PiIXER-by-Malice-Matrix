# GRABPIC Phase 2 Benchmarks

## Status

Performance gate: BLOCKED; no representative benchmark data captured. No consented labeled group-photo corpus or declared target production hardware was provided. Current integration fixtures are synthetic and cannot support claims about real gallery throughput, matching accuracy, or production capacity.

No 100-photo, 500-photo, multi-worker, large-index, concurrent-search, or storage-latency benchmark is reported as passed. The benchmark suite requires runtime access to PostgreSQL, Redis, ONNX weights, and an agreed test corpus; this run could not start pytest because the configured Python 3.13 base interpreter is inaccessible.

## Required benchmark record

For every run, record:

- Date, OS, CPU model/cores, GPU and driver, RAM, Python/OpenCV/pgvector versions.
- Model registry keys, model checksums, and CPU/GPU mode.
- Worker process count and per-worker concurrency.
- Dataset size, event photo count, detected-face/vector count, and storage provider.
- Upload duration; indexing wall time and per-photo p50/p95; failed/retried jobs.
- Exact vector count; search p50/p95 under single and concurrent load.
- Storage read p50/p95 and failure count.
- Recovery time after worker termination and broker interruption.
- Whether assets are synthetic, consented real imagery, or labeled identity pairs.

## Run plan

1. Run the upload-to-search test and Phase 1/Phase 2 regression suite on an isolated test database.
2. Upload 100 distinct photos; record enqueue, storage, processing, and face counts.
3. Repeat with 500 photos only if disk, RAM, CPU/GPU, and consented corpus permit.
4. Run one and multiple worker configurations and compare throughput and p95 latency.
5. Seed increasing event-scoped vector counts (for example 1k, 10k, 100k) in an isolated benchmark database; run concurrent searches and verify every query remains event/model scoped.
6. Inject worker termination and Redis unavailability, then measure recovery after the scheduled recovery task runs.
7. Repeat storage-read measurements for Local and S3-compatible providers; record provider and network conditions.

Keep benchmark inputs and database isolated from production. Do not store attendee selfie embeddings as benchmark fixtures. Treat small samples as exploratory and make no production-performance claim until the full record exists.
