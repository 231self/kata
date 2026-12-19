# Laravel Rust API discovery routes

## Why

The Inertia dashboard starts by loading registered projects, workspace options, OpenSpec changes, runners, models, and flow definitions. The Rust application currently returns only `/api/version`, so the dashboard cannot load any real selection data.

## What Changes

- Add read routes for health, configuration, graphs, registered projects, run options, workspaces, runners, models, and OpenSpec changes.
- Read returned data from configured project/workspace state and real checkouts; do not return empty placeholders or invented defaults when configuration is present.
- Add real HTTP feature tests using temporary configuration and checkouts.
