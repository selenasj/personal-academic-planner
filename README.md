# Personal Academic Planner

An **LLM-assisted, human-in-the-loop academic planning prototype** that helps a student revise a study plan when deadlines, availability, or preferences change. Python remains authoritative for schedule generation, constraint validation, state changes, and approval.

![Planner preview](assets/planner-preview.png)

## Problem

Study plans become outdated when a student loses an evening, receives a new task, or changes a preference. The system should not silently rewrite an approved schedule. This prototype keeps each proposed change reviewable: the student sees alternatives, trade-offs, validation results, and the exact revision that would be saved.

## What I worked on

This was an independent academic project. I designed and implemented the planning workflow, deterministic scheduling and validation, proposal and approval states, bilingual interface, user-controlled preferences, and regression tests. AI coding tools supported development.

The original course project reused two low-level instructor lab helpers. They are not included here. This portfolio copy contains small replacement modules for the OpenRouter request and local process lock. It also excludes instructor reference folders, course handouts, comparative-study materials, participant records, and submission files.

## Technical scope

- **OpenRouter LLM integration:** optional calls to `z-ai/glm-5.3-flash` for bounded request interpretation and explanations.
- **Schema-constrained structured outputs for the Basic Chat comparison:** `planner/baseline.py` sends a strict JSON Schema through `response_format`, then Python reconstructs and validates the candidate before showing checked results.
- **JSON contract plus Python checks in the interactive planner:** one-date availability parsing is checked against the user's literal date, time range, and scope before repair generation.
- **Python validation:** checks course ownership, required work hours, availability, fixed classes, overlaps, deadlines, the 15-hour weekly limit, and approval-time state consistency.
- **Version-aware approval:** checks input, memory, approved-plan, state, and proposal revisions so a stale browser state cannot approve an older proposal.
- **Human-in-the-loop workflow:** proposed plans remain separate from the approved plan until the student explicitly approves the current valid revision.
- **User-controlled preferences:** long-term preferences have separate preview, approval, rejection, editing, deletion, and restart-recovery flows.

## Workflow

![Architecture diagram](docs/architecture.png)

1. The student supplies tasks, deadlines, availability, and preferences.
2. The system routes the request to a bounded model-assisted parser or a focused local rule.
3. Python validates the interpreted request and the current inputs.
4. Python computes repair strategies and a before/after comparison.
5. The student selects, edits, approves, or rejects a proposal.
6. A version check blocks stale approval and commits only the inspected revision.

## Model and rule boundaries

- Python generates and validates schedules; the LLM does not calculate the authoritative allocation of study hours.
- The interactive planner's optional LLM handles only an explicit single-date availability request and explanations of already checked results.
- New-task clarification and course-day preference recognition use focused local rules rather than a general autonomous agent.
- Basic Chat uses a strict provider-side JSON Schema, followed by Python parsing, recalculation, and validation.
- Invalid, ambiguous, mismatched, or unstructured model output is rejected before a proposal is shown.
- The model cannot save preferences, approve a proposal, modify the approved plan, or write application state directly.
- Only an explicit user approval can replace the formal approved plan.

## Run locally

Requirements: Python 3.11 or later. The application uses only the Python standard library.

```bash
git clone https://github.com/selenasj/personal-academic-planner.git
cd personal-academic-planner
python3 server.py
```

Open the local address printed in the terminal, normally `http://127.0.0.1:8765`.

The core planner works without an API key. To enable the optional OpenRouter features:

```bash
cp .env.example .env
```

Add your own OpenRouter key to `.env`. Never commit that file.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

The reviewed portfolio copy passes 74 regression tests covering scheduling constraints, structured-output handling, proposal and approval separation, stale-version rejection, preference memory, persistence, and local HTTP boundaries. These are implementation checks, not evidence of production readiness or general LLM accuracy.

Post-study revisions passed these regression checks but were **not** evaluated in a second comparative user study.

## Examples

- [`examples/sample-inputs.md`](examples/sample-inputs.md) explains three synthetic requests and their intended routing.
- [`examples/sample-output.json`](examples/sample-output.json) shows a checked single-date interpretation. It is not a saved model transcript.

## Repository map

- `server.py` — local HTTP server
- `planner/` — scheduling, validation, intent handling, optional LLM integration, and approval logic
- `static/` — local bilingual web interface
- `tests/` — implementation and regression tests
- `dataset/project_data/` — small synthetic profile used by the local demonstration
- `examples/` — synthetic inputs and checked output example
- `docs/` — architecture diagram
- `assets/` — interface preview

## Known limitations

- Local academic prototype using a synthetic student profile; not a production deployment.
- Natural-language repair is currently focused on single-date availability changes.
- New-task clarification and course-day preferences use focused local rules.
- No Retrieval-Augmented Generation (RAG), Model Context Protocol (MCP), autonomous tool loop, or production deployment.
- The LLM can interpret bounded requests and explain checked results, but cannot directly modify the approved plan.
- Several planned change types remain unsupported.
- The bounded scheduler does not claim global optimality.
- Live-model quality depends on the selected model and is not covered by the offline test count.
- Post-study revisions were not evaluated in a second comparative study.

## Privacy, rights, and publication status

This portfolio copy excludes API keys, raw model-call logs, participant records, chat exports, course handouts, grading material, comparative-study materials, application documents, and instructor reference code. The included profile and examples are synthetic and use fictional course identifiers.

No open-source license is granted while the final code-rights review is pending; see [`LICENSE_PENDING.md`](LICENSE_PENDING.md). Do not redistribute this code unless a license is added.
