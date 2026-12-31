---
name: project-goals
description: Define binary pass/fail done checks and required verification proof per project type before implementing changes. Use when planning, scoping, or validating static web, simulation, Python tool, or full-stack work.
---

# Project Goals & Done Checks

First check zero-code feasibility: if built-in tools (browser, existing CLI, or a thin skill) already achieve the real goal without writing code, use that path instead of scoping a build just because you can.

Write binary pass/fail checks before editing code. Replace "looks good" with observable outcomes that fail when the change is wrong.

## Static Web & Portfolios (HTML/CSS/JS, GitHub Pages)
- Done when: rendered DOM asserts expected content and navigation, forbidden/unverified claims are absent, responsive layout holds at mobile and desktop widths, and assets/WASM load with zero runtime errors.
- Proof: headless render/check script output (e.g., `jsdom`/`playwright`) or `chrome_devtools` console + network + DOM check across changed views.

## Interactive 3D & Engineering Simulations
- Done when: domain invariants hold (units, mass/energy balance, boundary clamps), controls mutate the expected simulation state, and frame/WebGL/WASM initialization succeeds cleanly.
- Proof: numeric check of key operating points plus live runtime trace/error check; state separately whether physical accuracy vs. visual rendering was verified.

## Python Tools, Gateways & Kernels (`uv`, FastAPI, pytest)
- Done when: `pytest` covers happy path, invalid input, and tamper/boundary cases; `ruff` passes; schemas round-trip cleanly; backend labels match what actually executed (e.g., reference model vs. compiled binary).
- Proof: exact test/lint command output, plus explicit note of any platform-gated checks not run locally (e.g., x86-64 Linux build).

## Full-Stack & Multi-Service Apps
- Done when: primary user flow succeeds end-to-end (UI action -> real request -> persisted/updated state -> rendered result), and at least one error/timeout state degrades cleanly.
- Proof: observed request/response, resulting state/DOM change, and zero unhandled console/server errors—never mocked tests alone for wiring claims.

## Reporting Contract
Every completion claim states: (1) check run, (2) concrete observed output or delta, and (3) what remains unverified and why.
