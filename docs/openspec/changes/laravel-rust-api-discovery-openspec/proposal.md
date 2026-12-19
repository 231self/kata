# Laravel Rust OpenSpec discovery endpoints

## Why

OpenSpec listing, reading, preview, and canonical digests are a self-contained file-format contract with security bounds. Keeping them separate from project/runner discovery makes the work small and gives it fixed digest vectors.

## What Changes

- Add OpenSpec change listing, change reading, and Markdown preview routes from configured project checkouts.
- Pin paths, field order, size limits, symlink rejection, error statuses, and Python-compatible SHA-256 digest vectors.
- Verify the exact fixture digest and security/error cases through real HTTP tests.
