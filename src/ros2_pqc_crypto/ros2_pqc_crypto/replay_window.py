from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Tuple


@dataclass
class ReplayState:
    highest_sequence_seen: int = -1
    # Accepted sequences by ``sequence % window_size``. No two sequences inside the
    # window share a slot, so an entry is only overwritten once it left the window.
    slots: Dict[int, int] = field(default_factory=dict)


class ReplayWindow:
    def __init__(self, window_size: int = 64) -> None:
        if window_size <= 0:
            raise ValueError('replay_window_size must be a positive integer.')
        self._window_size = window_size
        self._states: Dict[Tuple[str, str], ReplayState] = {}

    def check_and_update(self, source_id: str, key_id: str, sequence: int) -> bool:
        state = self._states.setdefault((source_id, key_id), ReplayState())

        if state.highest_sequence_seen >= 0:
            cutoff = state.highest_sequence_seen - self._window_size
            if sequence <= cutoff:
                return False

        slot = sequence % self._window_size
        if state.slots.get(slot) == sequence:
            return False

        state.slots[slot] = sequence
        if sequence > state.highest_sequence_seen:
            state.highest_sequence_seen = sequence
        return True
