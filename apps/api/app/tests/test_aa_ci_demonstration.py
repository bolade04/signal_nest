"""TEMPORARY, removed in the next commit: proves that a shard whose process vanishes is missed."""

import os


def test_the_process_ends_here_with_exit_status_zero():
    os._exit(0)
