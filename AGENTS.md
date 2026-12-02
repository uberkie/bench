# Agent Instructions

## Workspace instructions

Read this file before working in the repository.

## User-provided instructions

Added 2026-12-01: Read the `AGENTS.md` file in the root directory. If no `AGENTS.md` is available, create it. Append any additional instructions with a date/timestamp. If a new instruction contradicts a previous instruction, explain why the change was made and remove or mark the contradicted instruction as not applicable so agents are not confused.

Added 2026-12-02 06:08:29 SAST: Benchmark direction: organize the five benchmark tests as Levels 1–5 with difficulty increasing exponentially at each level. Level 5 must be assembled entirely by the model without system-provided setup or help.

Not Applicable (superseded 2026-12-02 06:19:13 SAST): The earlier linear ×4 progression (4, 16, 64, 256, 1,024) was based on an incomplete reading of the user's scale; the user clarified that each level squares the previous value.

Clarified 2026-12-02 06:19:13 SAST: Use a recursive-square difficulty scale: Level 1 = 4, Level 2 = 4 × 4 = 16, Level 3 = 16 × 16 = 256, then continue the same rule through Levels 4 and 5.

Added 2026-12-02 06:23:06 SAST: The benchmark must not be passable through probability-only guessing. Success must depend on state-aware Magic decisions; matched scenarios should require different correct choices so a policy based only on aggregate probabilities fails.

Added 2026-12-02 06:28:41 SAST: Magic benchmark scenarios must include randomized land-draw trajectories that produce both mana flood and drought. The model must adapt decisions to the observed hand, board, and available mana.

Added 2026-12-02 06:28:41 SAST: Each benchmark seed may be used for one evaluation execution only. Mark it consumed when execution starts. Afterward, keep its result, state, and transcript immutable and read-only. Never reset, replay, or reuse a consumed seed for another scored attempt; a run interrupted after starting still consumes its seed.

Added 2026-12-02 06:34:44 SAST: From Level 3 onward, include Magic cards with forced-attack text (this creature attacks whenever able) and must-be-blocked text (all creatures able to block it must do so). The model must account for both restrictions when choosing attacks and blocks.
