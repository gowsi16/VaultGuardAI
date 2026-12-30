"""Current camera observations; track IDs are local to each camera."""

CATEGORIES = ('inside', 'outside', 'exclude')


def category(camera, zone_type):
    selected = camera.get('count_category')
    if selected in CATEGORIES:
        return selected
    return 'inside' if zone_type == 'vault_inside' else 'outside' if zone_type in ('vault_entrance', 'branch_entrance') else 'exclude'


def aggregate(rows, selected=None):
    """Report detections, never silently infer cross-camera identity."""
    chosen = [r for name, r in rows.items() if selected is None or name == selected]
    result = {}
    for kind in ('inside', 'outside'):
        required = [r for r in chosen if r['category'] == kind and r['required']]
        live = [r for r in required if r['status'] == 'Live']
        total = sum(r['count'] for r in live)
        partial = len(live) != len(required)
        result[kind] = dict(count=total,
                            status='Partial' if partial and live else 'Unavailable' if partial else 'Live' if live else 'Unavailable',
                            partial=partial,
                            unique_uncertain=len(live) > 1,
                            cameras=len(live))
    return result
