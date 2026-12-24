# burrmill-blood

A parallel rewrite of [burrmill](https://github.com/nuthatch-org/burrmill), an analytical SQL engine, in the [Blood](https://github.com/anomalyco/blood) language.

## Goal

Find out, with measured numbers, whether Blood can run columnar analytics (scan, filter, aggregation) correctly and competitively. Every result is checked differentially against the Rust burrmill engine and against DuckDB.

## Relationship to Rust burrmill

This repo runs in parallel. Rust `nuthatch-org/burrmill` stays live and maintained, and nothing in this repo changes it.

## Pre-alpha caveat

Blood is pre-alpha (pinned at v0.0.22, or the latest working release if that one fails to build). There is no backward compatibility promise before 1.0, so compiler and stdlib behavior may change between releases. Do not treat anything here as production-ready.

## Roadmap

1. **M1:** Columnar scan/filter/aggregation kernel in Blood, a head-to-head Rust burrmill vs Blood vs DuckDB benchmark, and a roughly 25-second terminal demo clip.
2. **M2:** Standalone CSV and Parquet reader in Blood, differentially tested against Rust burrmill and DuckDB.
3. **M3:** SQL parser and planner in Blood, verified differentially against DuckDB as the oracle.

Each milestone has a tracking issue in this repo.

## Upstream bugs

Real Blood compiler or stdlib bugs found here are reported to [`anomalyco/blood`](https://github.com/anomalyco/blood/issues) with a minimal reproducer, the Blood version, and the platform. Workarounds in this repo are labeled as such.

## Verification

See [verify.md](verify.md) for the checklist every change must pass.

## License

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT license ([LICENSE-MIT](LICENSE-MIT))

at your option.
