# Laravel Rust host configuration and security parity

## Why

The Rust application must preserve Kata’s host-only configuration and security boundaries while replacing its runtime.

## What Changes

- Preserve environment-based project/workspace policy, allowed host checks, runner executable/timeout/model configuration, check image, work root, and tracing settings.
- Preserve filtered runner environments, secret redaction, safe artifact paths, bounded logs, approval validation, and offline check guarantees.
- Reject browser requests or runner actions that cross configured host, workspace, path, or secret boundaries.
