from fiman.flood_mapping.basin import upstream_ids


def test_upstream_traversal():
    # 1 is the outlet (drains to the sea, 0). 2 and 3 drain to 1, 4 drains to 2.
    # 9 is a neighbouring coastal basin and must be excluded.
    next_down = {1: 0, 2: 1, 3: 1, 4: 2, 9: 0}
    assert upstream_ids(next_down, 1) == {1, 2, 3, 4}
    assert upstream_ids(next_down, 2) == {2, 4}
