# Laravel Rust configured discovery endpoints

## Why

The dashboard needs project, workspace, runner, model, flow, and configuration discovery from the Rust application. The previous combined discovery attempt left configuration sources ambiguous, so reviewers repeatedly found placeholder or fallback behavior.

## What Changes

- Pin the exact configuration sources for projects, workspace roots, runners, models, modes, planners, and flows.
- Add the configured discovery HTTP routes with explicit status codes and no process-directory defaults.
- Add fixed discovery fixtures and HTTP feature tests for configured values, unavailable resources, invalid paths, and missing configuration.
