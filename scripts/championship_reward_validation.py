#!/usr/bin/env python3
"""Validation and deterministic shuffle helpers for Championship rewards.

The retail FRONTB stores reward *payloads* (type/object/variant) separately from
an event-local requirement.  A safe shuffle moves only the payload tuple while
leaving each event's reward slot, completion requirement, event numbering, and
unlock graph untouched.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from championship_race_editor import ChampionshipData, RewardRule, format_milliseconds_value

REWARD_SHUFFLE_OFF = "Off"
REWARD_SHUFFLE_BALANCED = "Balanced — cars with cars, tracks with tracks"
REWARD_SHUFFLE_FULL = "Full — all validated reward payloads"
REWARD_SHUFFLE_MODES = (
    REWARD_SHUFFLE_OFF,
    REWARD_SHUFFLE_BALANCED,
    REWARD_SHUFFLE_FULL,
)

# GLOBALB's clean internal names are concise identifiers.  These seven names are
# the retail Championship car rewards; friendlier labels keep generated event
# descriptions readable without changing any binary IDs.
REWARD_CAR_DISPLAY_NAMES: Mapping[str, str] = {
    "CL55AMG": "Mercedes CL55 AMG",
    "TS50": "Ford TS50",
    "SPIDER": "Ferrari 360 Spider",
    "VANQUISH": "Aston Martin V12 Vanquish",
    "MURCIELAGO": "Lamborghini Murcielago",
    "CARRERAGT": "Porsche Carrera GT",
    "MCLARENLM": "McLaren F1 LM",
}


@dataclass(frozen=True)
class RewardPayload:
    reward_type: int
    object_id: int
    variant: int
    source_event: int

    @property
    def key(self) -> Tuple[int, int, int]:
        return self.reward_type, self.object_id, self.variant


@dataclass(frozen=True)
class RewardAudit:
    valid: bool
    reward_event_count: int
    reward_record_count: int
    car_reward_count: int
    track_reward_count: int
    win_requirement_count: int
    timed_requirement_count: int
    unique_payload_count: int
    issues: Tuple[str, ...]
    notes: Tuple[str, ...]

    @property
    def summary(self) -> str:
        state = "VALIDATED" if self.valid else "BLOCKED"
        return (
            f"{state}: {self.reward_record_count} reward slots — "
            f"{self.car_reward_count} cars, {self.track_reward_count} tracks; "
            f"{self.win_requirement_count} win and {self.timed_requirement_count} timed requirements"
        )


def reward_payloads_by_event(data: ChampionshipData) -> Dict[int, RewardPayload]:
    result: Dict[int, RewardPayload] = {}
    for event in sorted(data.events, key=lambda item: item.number):
        if not 1 <= event.number <= 30:
            continue
        if len(event.reward_indices) > 1:
            raise ValueError(
                f"Event {event.number} contains {len(event.reward_indices)} reward slots. "
                "The validated randomizer supports zero or one fixed-size reward slot per retail event."
            )
        if not event.reward_indices:
            continue
        reward = data.reward_rules[event.reward_indices[0]]
        result[event.number] = RewardPayload(
            reward_type=reward.reward_type,
            object_id=reward.object_id,
            variant=reward.variant,
            source_event=event.number,
        )
    return result


def reward_label(data: ChampionshipData, reward_type: int, object_id: int, variant: int) -> str:
    if reward_type == 0:
        internal = data.car_name(object_id)
        return REWARD_CAR_DISPLAY_NAMES.get(internal, internal.replace("_", " "))
    if reward_type == 1:
        label = data.track_name(object_id)
        if variant == 1:
            label += " II"
        return label
    return f"Unknown reward {reward_type}:{object_id}:{variant}"


def reward_requirement_text(condition_value: int) -> str:
    if condition_value > 8:
        return f"Beat {format_milliseconds_value(condition_value)}"
    if condition_value == 1:
        return "Win"
    suffix = "th" if 10 <= condition_value % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(condition_value % 10, "th")
    return f"Finish {condition_value}{suffix} or better"


def reward_unlock_sentence(
    data: ChampionshipData,
    reward_type: Optional[int],
    object_id: Optional[int],
    variant: Optional[int],
    condition_value: Optional[int],
) -> str:
    if reward_type is None or object_id is None or variant is None or condition_value is None:
        return "No bonus car or track reward."
    return f"{reward_requirement_text(condition_value)} to unlock {reward_label(data, reward_type, object_id, variant)}."


def audit_championship_rewards(data: ChampionshipData) -> RewardAudit:
    issues: List[str] = []
    notes: List[str] = []
    payloads: List[Tuple[int, int, int]] = []
    car_count = track_count = win_count = timed_count = 0
    reward_events = 0
    consumed_indices: List[int] = []

    for event in sorted(data.events, key=lambda item: item.number):
        if not 1 <= event.number <= 30:
            continue
        if len(event.reward_indices) > 1:
            issues.append(f"Event {event.number} has {len(event.reward_indices)} reward slots; expected zero or one.")
        for reward_index in event.reward_indices:
            reward_events += 1
            consumed_indices.append(reward_index)
            if not 0 <= reward_index < len(data.reward_rules):
                issues.append(f"Event {event.number} references reward index {reward_index} outside the table.")
                continue
            reward = data.reward_rules[reward_index]
            payloads.append((reward.reward_type, reward.object_id, reward.variant))
            if reward.reserved != 0:
                issues.append(f"Reward {reward_index} reserved byte is {reward.reserved}, expected 0.")
            if reward.reward_type == 0:
                car_count += 1
                if reward.object_id not in data.cars:
                    issues.append(f"Reward {reward_index} car ID {reward.object_id} does not resolve in GLOBALB.")
            elif reward.reward_type == 1:
                track_count += 1
                if reward.object_id not in data.tracks:
                    issues.append(f"Reward {reward_index} track code 0x{reward.object_id:02X} does not resolve in GLOBALB.")
                if reward.variant not in {0, 1}:
                    issues.append(f"Reward {reward_index} track variant {reward.variant} is outside confirmed 0/1 values.")
            else:
                issues.append(f"Reward {reward_index} has unsupported type {reward.reward_type}.")

            rule = event.completion_rule
            if not rule:
                issues.append(f"Event {event.number} has a reward but no completion rule.")
            elif reward.condition_value > 8:
                timed_count += 1
                if rule.condition_type != 2 or reward.condition_value != rule.value:
                    issues.append(
                        f"Event {event.number} timed reward requirement {reward.condition_value} does not match "
                        f"its time completion rule ({rule.condition_type}, {rule.value})."
                    )
            else:
                win_count += 1
                if reward.condition_value < 1 or reward.condition_value > 8:
                    issues.append(f"Event {event.number} position reward requirement is invalid: {reward.condition_value}.")
                elif rule.condition_type != 1:
                    issues.append(f"Event {event.number} has a position reward but completion type {rule.condition_type}.")
                elif reward.condition_value > rule.value:
                    issues.append(
                        f"Event {event.number} reward requirement Finish {reward.condition_value} is easier than "
                        f"the event completion requirement Finish {rule.value}."
                    )

    if len(consumed_indices) != len(set(consumed_indices)):
        issues.append("At least one reward-table record is referenced by multiple retail events.")
    expected = list(range(len(data.reward_rules)))
    # The retail Championship owns indices 0..19. Index 20 belongs to the shared
    # bonus Event 32 and must never enter a 30-event shuffle.
    retail_expected = list(range(reward_events))
    if sorted(consumed_indices) != retail_expected:
        issues.append(
            "Retail Championship reward indices are not a contiguous event-order range; "
            f"found {sorted(consumed_indices)}, expected {retail_expected}."
        )
    if reward_events == 0:
        issues.append("No retail Championship reward slots were found.")

    notes.extend((
        "Reward payloads are type/object/variant; the destination event keeps its own requirement.",
        "Event numbering, completion rules, and the event-unlock graph are not modified by reward shuffling.",
        "The clean campaign uses reward cars and tracks inside Championship before they are unlocked for Challenge modes, "
        "so reward order does not gate Championship eligibility or track access.",
    ))
    return RewardAudit(
        valid=not issues,
        reward_event_count=reward_events,
        reward_record_count=len(consumed_indices),
        car_reward_count=car_count,
        track_reward_count=track_count,
        win_requirement_count=win_count,
        timed_requirement_count=timed_count,
        unique_payload_count=len(set(payloads)),
        issues=tuple(issues),
        notes=tuple(notes),
    )


def build_reward_assignment(
    data: ChampionshipData,
    mode: str,
    rng,
) -> Tuple[Dict[int, RewardPayload], RewardAudit]:
    audit = audit_championship_rewards(data)
    if mode == REWARD_SHUFFLE_OFF:
        return reward_payloads_by_event(data), audit
    if mode not in REWARD_SHUFFLE_MODES:
        raise ValueError(f"Unsupported reward shuffle mode: {mode}")
    if not audit.valid:
        raise ValueError("Reward shuffle safety audit failed:\n- " + "\n- ".join(audit.issues))

    original = reward_payloads_by_event(data)
    events = sorted(original)
    assignment: Dict[int, RewardPayload] = {}
    if mode == REWARD_SHUFFLE_FULL:
        shuffled = list(original.values())
        rng.shuffle(shuffled)
        assignment = dict(zip(events, shuffled))
    else:
        by_type: Dict[int, List[RewardPayload]] = defaultdict(list)
        destination_by_type: Dict[int, List[int]] = defaultdict(list)
        for event_number in events:
            payload = original[event_number]
            by_type[payload.reward_type].append(payload)
            destination_by_type[payload.reward_type].append(event_number)
        for reward_type in sorted(by_type):
            shuffled = list(by_type[reward_type])
            rng.shuffle(shuffled)
            assignment.update(zip(destination_by_type[reward_type], shuffled))

    original_multiset = Counter(payload.key for payload in original.values())
    generated_multiset = Counter(payload.key for payload in assignment.values())
    if generated_multiset != original_multiset:
        raise RuntimeError("Reward shuffle changed the retail reward payload multiset.")
    if set(assignment) != set(events):
        raise RuntimeError("Reward shuffle did not assign exactly one payload to every existing reward slot.")
    return assignment, audit
