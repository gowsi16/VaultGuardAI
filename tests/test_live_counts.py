from core.live_counts import aggregate, category


def row(kind, count, status='Live', required=True):
    return dict(category=kind, count=count, status=status, required=required)


def test_categories_follow_zone_and_manual_override():
    assert category({}, 'vault_inside') == 'inside'
    assert category({}, 'vault_entrance') == 'outside'
    assert category({}, 'branch_entrance') == 'outside'
    assert category({'count_category': 'exclude'}, 'vault_inside') == 'exclude'
    assert category({'count_category': 'inside'}, 'branch_entrance') == 'inside'


def test_camera_filter_and_overlapping_views_are_uncertain():
    rows = {'a': row('outside', 2), 'b': row('outside', 1), 'vault': row('inside', 3)}
    all_counts = aggregate(rows)
    assert all_counts['outside']['count'] == 3
    assert all_counts['outside']['unique_uncertain']
    assert aggregate(rows, 'a')['outside']['count'] == 2
    assert aggregate(rows, 'vault')['inside']['count'] == 3


def test_offline_required_camera_makes_partial_total():
    rows = {'a': row('outside', 2), 'b': row('outside', 0, 'Unavailable')}
    assert aggregate(rows)['outside']['status'] == 'Partial'
    assert aggregate(rows)['outside']['count'] == 2
    assert aggregate({'b': rows['b']})['outside']['count'] == 0


def test_zero_requires_healthy_observation():
    assert aggregate({'a': row('inside', 0)})['inside']['count'] == 0
    assert aggregate({'a': row('inside', 0, 'Connecting')})['inside']['count'] == 0
