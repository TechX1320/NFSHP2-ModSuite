# Championship Events

The **Championship events** tab provides structured access to the World Racing Championship event tree, related language records, completion requirements, rewards, eligibility, opponent rosters, lap settings, batch tools, and randomization.

![Championship event table auto-loaded from a workspace](../screenshots/V0.12.12_Championship_Auto_Loaded_Events.png)

## Structured event editing

1. Open and unpack the active ISO workspace.
2. Select the Championship tab and scan or refresh the active workspace when needed.
3. Select an event from the decoded event list.
4. Use the structured sections rather than raw offsets whenever a mapped control is available.
5. Stage changes, review the generated summary, and save through the guarded FRONTB workflow.
6. Review synchronization and validation results in the Log tab.
7. Build and test a separate ISO.

![Structured Championship event editor](../screenshots/V0.12.12_Championship_Structured_Event_Editor.png)

## Major editable areas

- General event identity and mapped redirects
- Race configuration and completion rules
- Reward entries
- Titles and descriptions through language records
- Eligibility references
- Opponent presets and variable rosters
- Lap counts
- Batch campaign changes
- Seeded randomizer configurations

![Reward editing](../screenshots/V0.12.17_Championship_Reward_Editor.png)

![Eligibility editing](../screenshots/V0.12.19_Championship_Eligibility_Phase1.png)

![Opponent editing](../screenshots/V0.12.20_Championship_Opponents_Phase2.png)

## Batch editing and randomization

Before changing many events:

1. Export or save an audit of the current campaign.
2. Use a reproducible randomizer seed.
3. Review every compatibility warning.
4. Prefer redirects to known retail structures over inventing unsupported table shapes.
5. Apply the recommended compatibility bundle when the tool calls for it.
6. Keep the generated report with the mod so the configuration can be reproduced.

![Championship randomizer creator](../screenshots/V0.12.22_Champ_Randomizer_Creator.png)

## Risk levels

Simple redirects to existing retail records are generally lower risk than custom or variable structures. Unusual selectors are not always ordinary car IDs. A structurally valid save still needs gameplay testing for unlock progression, event completion, rewards, opponents, and campaign continuity.
