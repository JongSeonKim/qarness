from enum import IntEnum


class LifespanStage(IntEnum):
    """Lifespan execution stage."""

    core = 0
    plugin = 1
    tail = 2
