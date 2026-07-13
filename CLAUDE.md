# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Purpose and Standard

This project is a **portfolio showcase** -- built to demonstrate production-grade AI engineering to recruiters and the wider world. It should not look like a tutorial exercise or a weekend script. Every design decision, every file, every pattern should reflect how a senior AI engineer would build this in a real company.

When suggesting approaches, always ask: "Would this hold up in a production system at scale?" Prefer patterns that show depth -- proper eval pipelines, RAG with real vector retrieval, clean separation of concerns, externalized config -- over quick shortcuts that just make it work.

The bar is: a recruiter with engineering depth looks at this repo and says "this person knows what they're doing."

## Long-Term Goal (North Star -- read this before making any architectural decision)

Eva is not a Q&A chatbot. The end goal is a **stateful, transactional AI agent** that:

- **Remembers users across sessions** -- Eva knows who the user is, what policies they hold, and what they have done before. This is not session memory; it is persistent memory backed by DynamoDB.
- **Takes real actions** -- users can order new insurance plans, upgrade existing ones, and view their policy history. Eva executes these via Claude tool use against a real database, not just answers questions.
- **Works reliably at scale** -- designed for 100+ concurrent users across 100s of conversation turns without degrading, hallucinating user data, or losing state.
- **Earns trust through reliability** -- an agent that forgets, invents policy details, or fails mid-transaction is worse than no agent. Every design decision should bias toward correctness and reliability over feature breadth.

Any suggestion that shortcuts persistence, skips user context, or works only for a single demo session is moving away from this goal. Hold the line.

---

## Cost Awareness

Always flag cost implications -- especially for AWS and API-based solutions. A design that works fine at demo scale can spiral at production scale without warning. Before proposing or implementing any solution involving AWS, Claude API, or third-party APIs, explicitly call out:

- **DynamoDB write patterns**: Rewriting a growing List/Map attribute on every operation charges per KB written -- cost grows with payload size. Prefer individual item writes over appending to a single large item.
- **Claude input tokens**: Conversation history is resent in full on every turn. At 100 turns, the history dominates input token cost. Flag when a design will cause token accumulation and suggest mitigations (sliding window, summarisation).
- **Per-request API calls**: Voyage (1 call/turn), Claude (1-2 calls/turn), Pinecone (1 call/turn) -- at 100 users × 100 turns, these multiply. Always state the call volume at target scale.
- **DynamoDB PAY_PER_REQUEST vs provisioned**: PAY_PER_REQUEST scales to zero when idle (right for this project) but can be more expensive under sustained high load than provisioned capacity.
- **S3 GET costs**: S3 is cheap but not free. Designs that call S3 per user request instead of once at startup will cost orders of magnitude more at scale.

If a simpler or cheaper alternative exists for the same outcome, say so even if not asked. Cost spirals are architecture bugs.

## Engineering Document Ownership

Each document in `engineering/` has a distinct purpose -- do not mix content between them:

- `architecture.md` -- current system design only: component map, data flows, schemas, what's in code vs prompt-enforced. No rationale, no history, no rejected options.
- `DesignDecisions.md` -- the WHY behind decisions: trade-offs considered, options rejected, what failed and why. All reasoning lives here, not in architecture.md.
- `project_plan.md` -- what's been built and what's next. Phases, steps, roadmap.
- `show_improvements.md` -- chronological changelog of major changes.
- `prompt_evaluation.md` -- eval pipeline design and test case details.

When updating documentation after implementation work: facts about the current design go in `architecture.md`; reasoning and trade-offs go in `DesignDecisions.md`.

## After Every Answer

After answering any question about the code or project, update `understanding.md` with the Q&A BUT ONLY IF IT IS ALREADY NOT TAKEN CARE IN OTHER DOCUMENTS for e.g. in architecture.md or designDecision.md or project_plan.md . Follow the rules in `.claude/skills/update-understanding/SKILL.md` for how to format the update -- include examples, code snippets, process flows, and timestamps for new sections only.

## Memory Updates

After completing any significant implementation work in a session, update the project memory files at `C:\Users\shekh\.claude\projects\C--AIAGENTS-CustomerSupport\memory\` with: current phase, what was just built, key decisions made, and what the next step is. This is how the next session resumes without needing re-explanation.

## Design Constraints -- Session Persistence

Eva writes conversation state to DynamoDB at two checkpoints only: every `COMPRESSION_THRESHOLD` turns (currently 5), and before irreversible actions (`place_order`, `upgrade_policy`). There is no per-turn write.

**Known limitation:** Any session shorter than `COMPRESSION_THRESHOLD` turns that ends via browser close is lost -- the messages never reached DynamoDB. If a user mentioned something (e.g., interest in a plan) in a short session and Eva did not call `remember_fact`, that information will not be available in the next session.

**Do not add per-turn DynamoDB writes to fix this.** The design trades a small data-loss window for lower write cost and simpler code. The correct mitigations are:
1. Keep `COMPRESSION_THRESHOLD` low enough that most real conversations get checkpointed (currently 5 turns).
2. Ensure Eva calls `remember_fact` aggressively for any concrete fact -- plan interest, vehicle details, aliases -- so key facts are stored independently of the conversation buffer.

Do not add per-turn heartbeat writes as a fix. A heartbeat rewrites the entire growing message list on every turn -- at turn 30 you are paying for a 30-message payload, not a 1-message delta. Cost per write grows linearly with conversation length (write amplification). The checkpoint+compression approach avoids this: after each compression write the stored payload is always bounded to `summary + COMPRESSION_KEEP_RAW messages`, regardless of how long the conversation has run. That bound is the point of the design.

## Code Preservation Principle

Never delete or remove old code, constants, or data unless it is causing an active conflict or creating serious confusion. Instead:
- Comment the code out
- Add a short inline note explaining why it is no longer active and what replaced it
- Example: `# STATIC_CAR_INSURANCE = KNOWLEDGE["car_insurance"]["content"]  # superseded by PDF ingestion + Pinecone retrieval (Phase 3)`

This applies to scripts, config constants, functions, and data files. Prefer a commented-out line over a missing one -- the history of what changed and why is valuable.
