---
name: empirical-research
description: Primary-source verification, falsifying prototypes, conviction checks, and blind A/B evaluation rules. Use when researching facts, validating technical assumptions, benchmarking models/designs, or preparing quantitative analyses.
---

# Empirical Research

## Primary-Source Verification
- Anchor every quantitative claim, operating parameter, citation, or buyer/market fact to an inspectable primary source (paper page/excerpt, report, official spec, or live run output).
- Keep verified facts and estimates/guesstimates in separate labeled columns or sections; never blend inferred values into confirmed data.
- Preserve traceability from each output field back to its exact source excerpt and flag contradictions or missing reports explicitly.

## Falsifying Prototypes Before Committing
- Build the smallest throwaway probe designed to disprove your core assumption (single-paper fixture, minimal proxy, local reference kernel) before investing in full architecture.
- Define the kill criterion upfront: what observation stops the approach immediately instead of inviting sunk-cost patches.

## Conviction Check
- State your current hypothesis, the strongest counter-evidence or failed runs, and what concrete evidence would flip your recommendation.
- Publish or log failed experiments alongside successes; never conflate "not yet tested on target hardware" with "verified".

## Blind A/B Comparison
- Fix inputs, environment, and scoring rubric before running variants.
- Mask variant labels during judgment (prompts, model outputs, UI concepts, or implementations) to prevent brand/recency bias.
- Score on concrete failure modes and real tasks, report exact deltas and sample size, and record ties honestly.
