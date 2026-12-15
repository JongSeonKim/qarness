"""Release channels shared by the controller and daemon."""

from typing import Literal

type Channel = Literal['test', 'production']
CHANNELS = ('test', 'production')
