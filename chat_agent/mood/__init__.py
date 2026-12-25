"""Mood tracking for the chat agent. The whole feature lives here, behind one flag (MOOD_TRACKING=0 turns it off);
see the chat agent README for the rollback procedure."""
from .mood import Mood, OrchSwitch, enabled

__all__ = ["Mood", "OrchSwitch", "enabled"]
