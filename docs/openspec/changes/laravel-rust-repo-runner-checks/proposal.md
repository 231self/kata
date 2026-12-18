# Laravel Rust repository, runner, and check isolation parity

## Why

Kata’s workflow engine needs safe external effects: project/workspace boundaries, sealed candidates, runner processes, Docker checks, and patch handoffs.

## What Changes

- Port project registration, allowed workspace roots, discovered Git/jj workspaces, and run workspace selection.
- Port private bare repositories, sealed candidate commits, diff generation, patch verification/application, jj commit handoff, and GitHub draft pull requests.
- Port runner discovery, per-node model settings, filtered subprocess environments, timeouts, retries, and live runner event streams.
- Port isolated offline Docker checks and artifact/work-root layout.
