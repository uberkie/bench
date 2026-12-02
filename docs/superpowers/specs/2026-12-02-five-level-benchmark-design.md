# Five-Level MTG Benchmark Design

**Status:** Draft for user review

## Intent

Turn the current five benchmark components into Levels 1–5, with difficulty rising exponentially. Level 5 must require the model to assemble the complete solution from a blank start without system-provided setup, hints, examples, or answer-revealing options.

## Current state

The benchmark has four Historic games (Light-Paws, Heliod, Eldrazi, Jelly), each scored on a four-step chain plus a win, and a separate Turing puzzle. The game tasks have used fixed reference seeds; these may remain for development and regression, while confirmatory runs use fresh one-use seeds. Randomized land-draw trajectories must include mana-flood and mana-drought situations. The Turing task currently supplies a program description and input, puts the machine components in the model's hand, and exposes an action that names the 42 tape.

## Goals

- Present five ordered levels using the existing five task families.
- Preserve the task's stated objective, legal action interface, and existing 747-point maximum unless a later approved design changes scoring.
- Use the recursive-square search-space scale: Level 1 = 4, Level 2 = 4² = 16, Level 3 = 16² = 256, Level 4 = 256² = 65,536, and Level 5 = 65,536² = 4,294,967,296.
- Interpret these values as plausible candidate paths or configurations, not sequential game actions. Literal action counts at Levels 4 and 5 would exceed the current one-game format. Calibrate the structural search-space proxy using held-out runs before describing measured difficulty as exponential.
- Count only plausible state-dependent branches that can change progress toward the objective; repeated priority passes do not count. The exact representation of the path space remains a design decision.
- Make Level 5 start from a blank board and blank machine state. The model selects needed pieces from an unconfigured candidate catalog, assembles the environment, constructs the transition table, predicts or demonstrates the machine's behavior, and constructs the 42 solution. The task goal, card/rule text, and JSON/action-ID protocol remain available; the Level 5 action set is rebuilt for construction, with no worked solution, preassembled state, hint, or answer-revealing action.
- Keep development seeds and transcripts separate from the sealed scoring set. Never use a prior successful trajectory to drive a scored run.
- Include randomized land draws that produce both mana flood and mana drought. Future draws remain unknown; decisions must use the current hand, board, and available mana.
- From Level 3 onward, include cards with both forced-attack rules (attack whenever able) and must-be-blocked rules (all creatures able to block this creature do so). Include both effects in Levels 3, 4, and 5 so the model must resolve forced combat choices together with other state dependencies at each level.
- In Levels 3 and 4, add at least one scored, state-dependent combat scenario per level where the model makes the relevant attack or block declaration. The engine must enforce attack-if-able and all-able-blockers effects in its legal action set. Proposed scoring call: fold these decisions into the existing level score budget to preserve the 747-point maximum.
- Make probability-only play fail: include matched scenarios with similar aggregate distributions but different current states and different correct actions. Score state-specific chain execution, not win rate or an action that is merely favorable on average. Random seeds make individual runs reproducible but are single-use.

## Non-goals

- Rewriting the Historic card rules or changing card legality.
- Claiming measured exponential difficulty from one model run or from the number of legal actions alone.
- Using the Turing puzzle as evidence that the task is Historic-legal.

## Proposed level order

1. **Light-Paws:** Aura cast and tutor chain with the smallest dependency set.
2. **Heliod:** lifegain, multiple triggers, and a lifelink attack.
3. **Eldrazi:** colorless mana, cast and enter triggers, a resource sacrifice, and forced attack/block constraints.
4. **Jelly:** counter replacement ordering, Scourge triggers, Ozolith storage, and delayed Jelly split.
5. **Turing from blank (current proposal):** full assembly and program construction, including the 42 task, with no prebuilt state or solution hints. This is not yet reconciled with the requirement that Level 5 include Magic combat cards.

The mapping is a starting proposal, not a claim that current fixed-seed versions already have this difficulty ordering. Each level must be tuned to its search-space target and checked independently.

## Approaches

- **Relabel the current fixed-seed tasks:** minimal change, but does not make the levels harder and remains vulnerable to transcript memorization.
- **Keep the five task families and tune them into a ladder:** preserves coverage while varying interaction, branching, and state dependencies by level. **Recommended**, following the user's five-test progression and Level 5 requirements.
- **Replace the five task families:** allows a cleaner progression but discards the benchmark's current coverage and requires a broader redesign.

## Constraints and open calls

- Fixed reference seeds are useful for development but cannot be the only confirmatory tasks after their trajectories have been observed.
- Level 5 structure is unresolved: the current Level 5 is a Turing-only task and has no Magic combat state, while the new requirement applies from Level 3 onward. Recommended resolution: make Level 5 a composite blank-start task with both a Magic combat state and the Turing assembly, so every component is assembled by the model. Alternative: move Turing outside the five-level ladder and make Level 5 a fifth Magic task. This choice affects task architecture and scoring.
- Levels 3–4 must expose scored combat decisions for the forced-attack and must-be-blocked rules. Proposed builder call: keep the 747 maximum by scoring these as part of the existing level chains, with engine-enforced legal attack and block assignments.
- Seed lifecycle: allocate each seed to one evaluation execution and mark it consumed as soon as that execution starts. Persist the resulting state, score, and raw transcript as immutable, read-only artifacts. Never reset, replay, or reuse a consumed seed for another scored attempt; an interrupted run still consumes its seed. Keep development, calibration, and sealed evaluation seeds in separate pools.
- Random mana conditions come from seeded land-draw trajectories. The test set must include both flood and drought states, expose the current game state to the model, and leave future draws unknown so actions must adapt to actual resources rather than a distribution-only policy.
- The task statement and JSON/action-ID protocol remain visible at every level. "No system help" at Level 5 means the model receives no preassembled game or machine, no hints or examples, and no action that reveals the answer. The model builds from an unconfigured candidate catalog; the environment still supplies legal actions for the construction interface.
- The current per-chain scores stay intact in the first design pass. Any additional level score or weighting requires a separate decision.
- Proposed Level 5 pass gate: complete the 42 construction as well as the base Turing assembly and execution. This needs user approval because the current 42 challenge is optional.
- The calibration cohort and inference settings must be fixed before a confirmatory run; they are not chosen yet.
- The distribution of plausible paths across scenarios, opponent pressure, and held-out seed counts will be set after this direction is approved and checked against the current engine.

## Acceptance

- The interface visibly labels all five tests as Levels 1–5 in the proposed order.
- The configured search-space targets follow the recursive-square sequence 4, 16, 256, 65,536, and 4,294,967,296.
- Randomized Magic draws include both mana flood and drought, and decisions adapt to the visible state.
- Levels 3–5 include forced-attack and must-be-blocked card effects, and the model chooses legal attacks and blocks under both restrictions.
- A policy based only on aggregate probabilities or action frequencies fails the paired scenarios; a policy that reads state and selects the corresponding line can complete them.
- Level 5 starts blank and requires model-chosen assembly and program construction from the candidate catalog; no hint or answer-bearing option is present.
- Evaluation uses fresh held-out seeds, each used exactly once; consumed results and raw trajectories are immutable and read-only. No earlier transcript is available to the evaluated participant.
- Tests show that the legacy reference tasks remain scoreable and that Level 5 cannot receive credit from a prefilled board, transition table, or preseeded output. The Level 5 pass gate is still subject to user approval.
- An independent calibration report shows level pass rates in descending order before the benchmark is described as empirically increasing in difficulty.
