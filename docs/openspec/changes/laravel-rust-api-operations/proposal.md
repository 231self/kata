# Laravel Rust workflow operator operations

## Why

Discovery, reads, starting runs, and approvals are not enough for the dashboard. Operators also edit flows, continue failed or stopped runs, stop or discard a run, delete finished runs, and download the verified patch.

## What Changes

- Add flow validation and optimistic-version flow saving routes.
- Add recovery proceed/retry, stop, discard changes, finished-run deletion, bulk deletion, and feedback routes with durable state and conflict rules.
- Add verified feature patch download and HTTP integration tests for every operation and its failure cases.
