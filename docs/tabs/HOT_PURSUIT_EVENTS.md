# Hot Pursuit Events

The **Hot Pursuit events** tab edits the pursuit campaign's event tree while preserving mapped police, racer, eligibility, and compatibility constraints.

## Workflow

1. Open a prepared workspace containing the relevant FRONTB, language, and executable sources.
2. Refresh or scan the active campaign sources.
3. Select an event and review its mapped race, eligibility, opponent, and pursuit-specific fields.
4. Stage a small controlled change.
5. Apply any compatibility bundle recommended by the editor.
6. Save through the guarded bundle workflow.
7. Create a separate ISO and test event entry, pursuit behavior, completion, rewards, and return-to-menu flow.

## Randomizer guidance

Hot Pursuit randomization shares concepts with the Championship tools but must account for police-mode requirements and opaque retail selectors. Presets such as Fair Chaos include special handling that should not be replaced with blind numeric shuffling.

Use a repeatable seed, export the report, and do not assume every selector shown in raw data is a normal vehicle ID.

## Gameplay validation

Test both racer and You're the Cop contexts where applicable. Helicopters, roadblocks, spike strips, pursuit timers, and opponent/police behavior can depend on more than the visible event record.
