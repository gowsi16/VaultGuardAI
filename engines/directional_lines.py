"""Finite-segment, hysteretic line events for independently configured boundaries."""
from math import hypot


class DirectionalLines:
    def __init__(self, regions, loss=2, deadband=.02, confirmations=2, reverse=False):
        self.regions = [r for r in regions if r['kind'] in ('entry_line', 'exit_line')]
        self.loss, self.deadband, self.confirmations = loss, deadband, confirmations
        self.reverse = bool(reverse)
        self.tracks = {}

    def reset(self):
        self.tracks.clear()

    def observe(self, at, tracks, shape):
        self.tracks = {k:v for k,v in self.tracks.items() if (at-v['at']).total_seconds() <= self.loss}
        output = []
        for region in self.regions:
            (x, y), (u, v) = region['points']
            dx, dy = u-x, v-y
            length = hypot(dx, dy)
            if not length: continue
            for raw, box in tracks.items():
                point = ((box[0]+box[2])/(2*shape[1]), box[3]/shape[0])
                distance = ((point[1]-y)*dx-(point[0]-x)*dy)/length
                if self.reverse:
                    distance = -distance
                key = (region['id'], raw)
                old = self.tracks.get(key)
                if not old:
                    self.tracks[key] = dict(at=at, point=point, distance=distance, armed=distance < -self.deadband, crossed=False, count=0)
                    continue
                if at <= old['at']: continue
                if distance < -self.deadband:
                    old.update(armed=True, crossed=False, count=0)
                if old['armed'] and old['distance'] < 0 <= distance:
                    t = old['distance']/(old['distance']-distance)
                    cross = (old['point'][0]+t*(point[0]-old['point'][0]), old['point'][1]+t*(point[1]-old['point'][1]))
                    segment = ((cross[0]-x)*dx+(cross[1]-y)*dy)/(length*length)
                    old['crossed'] = 0 <= segment <= 1
                if old['crossed'] and distance > self.deadband:
                    old['count'] += 1
                    if old['count'] >= self.confirmations:
                        output.append((raw, 'ENTRY' if region['kind']=='entry_line' else 'EXIT'))
                        old.update(armed=False, crossed=False, count=0)
                else:
                    old['count'] = 0
                old.update(at=at, point=point, distance=distance)
        return list(dict.fromkeys(output))
