---
name: design-principles
description: Durable engineering, aesthetic, and publishing judgment tailored to zero-dependency web workbenches, minimal Python services, and honest technical prototypes. Use when shaping architecture, UI taste, or public deliverables.
---

# Design Principles

## Stack & Dependency Bias
- Prefer zero code over minimal code: if a built-in browser, existing CLI, or thin skill accomplishes the user's real goal directly, skip building custom API clients, OAuth flows, or scaffolding unless headless/bulk/scheduled execution is actually required.
- Default to zero build step and zero runtime dependencies for static sites and browser workbenches (plain HTML/CSS/JS, WebCrypto, self-contained artifacts).
- Add a dependency only when it eliminates substantial glue (e.g., LiteLLM for multi-provider routing) or protects correctness (e.g., Pydantic, pytest).
- Keep critical styling and standalone demos resilient to cache drift and offline opening when deployment simplicity matters.

## Aesthetic Discipline
- Aim for monograph/editorial clarity: strong hierarchy, generous whitespace, legible type, restrained color, and purposeful motion.
- Reject generic AI-slop defaults: unmotivated purple gradients, boxed KPI cards everywhere, decorative glow, filler icons, and hype copy.
- Visual polish serves comprehension; every chart, animation, or 3D control must clarify an underlying mechanism or decision.

## Privacy & Publishing Judgment
- Treat every public repo, static root, and deployed asset as permanently indexed.
- Exclude personal contact identifiers, internal drafts, raw reference exports, and working backups at authoring time rather than scrubbing after publish.

## First-Principles Precision
- Model domain quantities in exact units and representations (e.g., fixed-point integers, typed partial schemas, explicit source excerpts) instead of lossy floats or implied defaults.
- Separate verified production paths from prototypes, simulations, and reference models—label scope honestly in the UI and README.
- Never fake live results with silent fallbacks; surface uncertainty, missing data, and failed states plainly.
