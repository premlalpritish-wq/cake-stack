"""Reusable blinded build -> review (and arena A/B blind-judge) workflow.

Executed via Antigravity's `run_workflow` tool.
"""

import json
import random

BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "changed_files": {
            "type": "array",
            "items": {"type": "string"},
        },
        "verification_commands": {
            "type": "array",
            "items": {"type": "string"},
        },
        "branch_or_workspace": {"type": "string"},
    },
    "required": [
        "summary",
        "changed_files",
        "verification_commands",
        "branch_or_workspace",
    ],
    "additionalProperties": False,
}

REVIEW_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["approve", "block"]},
        "live_repros": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "file": {"type": "string"},
                    "issue": {"type": "string"},
                    "repro_command": {"type": "string"},
                    "observed_output": {"type": "string"},
                },
                "required": [
                    "file",
                    "issue",
                    "repro_command",
                    "observed_output",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdict", "live_repros"],
    "additionalProperties": False,
}

JUDGE_SCHEMA = {
    "type": "object",
    "properties": {
        "winner": {"type": "string", "enum": ["Option 1", "Option 2", "tie"]},
        "rationale": {"type": "string"},
        "graft_notes": {"type": "string"},
        "live_repros": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "option": {"type": "string", "enum": ["Option 1", "Option 2"]},
                    "file": {"type": "string"},
                    "issue": {"type": "string"},
                    "repro_command": {"type": "string"},
                    "observed_output": {"type": "string"},
                },
                "required": [
                    "option",
                    "file",
                    "issue",
                    "repro_command",
                    "observed_output",
                ],
                "additionalProperties": False,
            },
        },
    },
    "required": ["winner", "rationale", "graft_notes", "live_repros"],
    "additionalProperties": False,
}


def format_spec(goal_text, done_check_text, constraints_text):
    lines = [
        f"Goal:\n{goal_text}",
        f"Done check:\n{done_check_text}",
    ]
    if constraints_text:
        lines.append(f"Constraints:\n{constraints_text}")
    return "\n\n".join(lines)


def dedupe_paths(*path_lists):
    seen = set()
    ordered = []
    for items in path_lists:
        for raw in items or []:
            path = str(raw).strip()
            if path and path not in seen:
                seen.add(path)
                ordered.append(path)
    return ordered


def format_file_list(paths):
    if not paths:
        return "(none reported)"
    return "\n".join(f"- {p}" for p in paths)


goal = str(args.get("goal", "")).strip()
done_check = str(args.get("done_check", "")).strip()
if not goal:
    raise ValueError("args['goal'] is required and must be a non-empty string.")
if not done_check:
    raise ValueError("args['done_check'] is required and must be a non-empty string.")

constraints_raw = args.get("constraints", "")
if isinstance(constraints_raw, list):
    constraints = "\n".join(f"- {str(c).strip()}" for c in constraints_raw if str(c).strip())
else:
    constraints = str(constraints_raw or "").strip()

arena = bool(args.get("arena", False))
in_place = bool(args.get("in_place", False))
raw_max_rounds = args.get("max_rounds", 2)
if raw_max_rounds is None or isinstance(raw_max_rounds, bool):
    raw_max_rounds = 2
max_rounds = max(1, min(int(raw_max_rounds), 2))

primary_workspace = WORKSPACES[0] if WORKSPACES else "(none)"
spec_text = format_spec(goal, done_check, constraints)

log(
    f"mode={'arena' if arena else 'standard'} "
    f"max_rounds={max_rounds} "
    f"in_place={in_place} "
    f"primary_workspace={primary_workspace}"
)

if arena:
    if in_place:
        log("Note: in_place=True is ignored in arena mode; both builders run in isolated branches.")

    phase("Arena Build")
    labels = ["A", "B"]

    def make_arena_builder(label):
        builder_prompt = (
            f"Implement task (Builder {label})\n\n"
            f"{spec_text}\n\n"
            "Instructions:\n"
            "- Work strictly inside your assigned isolated workspace branch.\n"
            "- Make the minimal complete change that satisfies the goal and constraints.\n"
            "- Run live verification matching the done check.\n"
            "- Return summary, changed_files, verification_commands, and exact branch_or_workspace "
            "(absolute workspace path and git branch name if applicable) via finish."
        )
        return agent(
            prompt=builder_prompt,
            schema=BUILD_SCHEMA,
            role=f"Builder {label}",
            workspace="branch",
        )

    build_results = await parallel(labels, make_arena_builder)
    candidates = list(zip(labels, build_results))
    for label, res in candidates:
        log(
            f"Builder {label} finished: workspace={res['branch_or_workspace']} "
            f"files={len(res['changed_files'])}"
        )

    phase("Blind Judge")
    random.shuffle(candidates)
    option_map = {
        "Option 1": candidates[0][0],
        "Option 2": candidates[1][0],
    }
    opt1 = candidates[0][1]
    opt2 = candidates[1][1]

    # Intentionally blind: pass ONLY task spec, changed_files, and branch_or_workspace.
    # Zero builder identities, prompts, summaries, verification commands, or rationales.
    judge_prompt = (
        "Blind judge Option 1 vs Option 2\n\n"
        f"{spec_text}\n\n"
        "Option 1:\n"
        f"- branch_or_workspace: {opt1['branch_or_workspace']}\n"
        "- changed_files:\n"
        f"{format_file_list(dedupe_paths(opt1['changed_files']))}\n\n"
        "Option 2:\n"
        f"- branch_or_workspace: {opt2['branch_or_workspace']}\n"
        "- changed_files:\n"
        f"{format_file_list(dedupe_paths(opt2['changed_files']))}\n\n"
        "Instructions:\n"
        "- You are judging two blind implementations strictly from disk state, git diffs, and live execution.\n"
        "- Inspect the actual files/diffs inside each branch_or_workspace and run live verification against the done check and constraints.\n"
        "- Record only verified live reproductions in live_repros (command executed + exact observed output). Zero style nitpicks.\n"
        "- Pick winner ('Option 1', 'Option 2', or 'tie'), justify strictly with observed evidence in rationale, "
        "and note any specific improvements worth grafting from the other option in graft_notes.\n"
        "- Return the result via finish."
    )

    judge_result = await agent(
        prompt=judge_prompt,
        schema=JUDGE_SCHEMA,
        role="Blind Judge",
        workspace="inherit",
    )

    unblinded_winner = option_map.get(judge_result["winner"], "tie")
    log(
        f"Unblinded mapping: Option 1=Builder {option_map['Option 1']}, "
        f"Option 2=Builder {option_map['Option 2']}"
    )
    log(f"Winner: {judge_result['winner']} (Builder {unblinded_winner})")
    log(f"Rationale: {judge_result['rationale']}")
    log(f"Graft notes: {judge_result['graft_notes']}")
    if judge_result["live_repros"]:
        log(f"Live repros: {json.dumps(judge_result['live_repros'], indent=2)}")

    report = {
        "mode": "arena",
        "option_map": option_map,
        "workspaces": {
            "Option 1": opt1["branch_or_workspace"],
            "Option 2": opt2["branch_or_workspace"],
        },
        "judge": judge_result,
        "unblinded_winner": unblinded_winner,
    }
    print(json.dumps(report, indent=2))
else:
    builder_workspace = "inherit" if in_place else "branch"

    phase("Build")
    builder = agent(
        prompt=(
            "You are the Builder agent.\n"
            "Implement the requested task cleanly inside your assigned workspace and verify it "
            "against the done check. On every turn, return accurate summary, changed_files, "
            "verification_commands, and exact branch_or_workspace (absolute workspace path and "
            "git branch name if applicable) via finish."
        ),
        role="Builder",
        workspace=builder_workspace,
    )

    build_prompt = (
        f"Implement task\n\n"
        f"{spec_text}\n\n"
        "Instructions:\n"
        "- Make the minimal complete change that satisfies the goal and constraints.\n"
        "- Run live verification matching the done check before calling finish."
    )
    build_result = await builder(build_prompt, schema=BUILD_SCHEMA)
    tracked_files = dedupe_paths(build_result["changed_files"])
    target_workspace = build_result["branch_or_workspace"]
    log(f"Initial build finished: workspace={target_workspace} files={len(tracked_files)}")

    phase("Blind Review")
    final_review = None
    rounds_run = 0

    for round_num in range(1, max_rounds + 1):
        rounds_run = round_num

        # Intentionally blind: pass ONLY task spec, changed_files, and branch_or_workspace.
        # Zero builder summary, prose, verification commands, or prior round commentary.
        reviewer_prompt = (
            f"Blind review round {round_num}/{max_rounds}\n\n"
            f"{spec_text}\n\n"
            f"Target branch_or_workspace: {target_workspace}\n"
            "Changed files:\n"
            f"{format_file_list(tracked_files)}\n\n"
            "Instructions:\n"
            "- Inspect the actual diff and file contents inside branch_or_workspace directly.\n"
            "- Run live verification commands against the done check and constraints.\n"
            "- Return verdict='block' ONLY when you have at least one verified live reproduction "
            "with an executed repro_command and exact observed_output.\n"
            "- Zero style nitpicks, zero speculative concerns, zero unexecuted hypotheses.\n"
            "- If no live defects reproduce, return verdict='approve' and live_repros=[].\n"
            "- Return the result via finish."
        )

        review_result = await agent(
            prompt=reviewer_prompt,
            schema=REVIEW_SCHEMA,
            role=f"Blind Reviewer (R{round_num})",
            workspace="inherit",
        )
        final_review = review_result

        repros = review_result["live_repros"]
        log(
            f"Round {round_num}/{max_rounds}: verdict={review_result['verdict']} "
            f"live_repros={len(repros)}"
        )

        if review_result["verdict"] == "approve":
            break

        if not repros:
            log("WARNING: Reviewer returned verdict='block' with empty live_repros.")

        if round_num < max_rounds:
            # Send ONLY the structured live_repros list back to the Builder.
            fix_prompt = (
                "Fix live reproductions\n\n"
                "Live reproductions reported by independent verification:\n"
                f"{json.dumps(repros, indent=2)}\n\n"
                "Fix every reproduced issue, re-run verification, and return updated "
                "summary, changed_files, verification_commands, and branch_or_workspace via finish."
            )
            build_result = await builder(fix_prompt, schema=BUILD_SCHEMA)
            tracked_files = dedupe_paths(tracked_files, build_result["changed_files"])
            target_workspace = build_result["branch_or_workspace"]
            log(
                f"Fix turn {round_num} finished: workspace={target_workspace} "
                f"files={len(tracked_files)}"
            )
        else:
            log(
                f"Reached max_rounds ({max_rounds}). Stopping for human decision.\n"
                f"Final verdict: {review_result['verdict']}\n"
                f"Remaining live_repros: {json.dumps(repros, indent=2)}"
            )

    del builder

    report = {
        "mode": "standard",
        "rounds_run": rounds_run,
        "max_rounds": max_rounds,
        "workspace": target_workspace,
        "changed_files": tracked_files,
        "verdict": final_review["verdict"] if final_review else None,
        "live_repros": final_review["live_repros"] if final_review else [],
    }
    print(json.dumps(report, indent=2))
