# Security

## Sandbox model

- Read-only: kernels and readers open input files for reading only and never modify source data.
- SELECT-only: the M3 SQL surface accepts queries only. DDL, DML, COPY, ATTACH, INSTALL, LOAD, and file-writing statements are rejected.
- No network access is needed or used by the kernels, readers, or planner.

## Resource bounds

- Hard memory limit per run (configurable, with a documented default) and a hard cap on threads.
- Input size limits on file and row-group sizes; oversized or malformed inputs fail with an error instead of allocating without bound.
- Malformed CSV and Parquet inputs must not crash with memory unsafety; fuzz or malformed-input tests are added as readers land.

## Data handling

- No telemetry and no usage reporting.
- No logging of secrets, tokens, environment values, or file contents. Logs may include file paths, row counts, and timings only.

## Pre-alpha Blood runtime caveats

- Blood v0.0.22 is pre-alpha. Its compiler, runtime, and stdlib have not had a security review by this project, and memory-safety or bounds guarantees may be incomplete.
- Treat Blood binaries as untrusted for untrusted inputs: run them on trusted local data, inside an OS sandbox or container with memory and CPU limits and no network, when processing files from outside sources.
- Pin the Blood version and record it, so behavior changes between releases are visible.
