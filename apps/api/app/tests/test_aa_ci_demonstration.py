"""TEMPORARY, removed two commits later: proves that one failing shard turns Backend quality red."""


def test_this_failure_is_deliberate():
    raise AssertionError("deliberate: CI demonstration of a failed shard")
