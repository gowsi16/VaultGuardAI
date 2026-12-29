"""Local, versioned settings for recording, retention and reporting."""
from copy import deepcopy
from datetime import datetime
import json
import math
import uuid

DEFAULTS = {
    'recording': {'enabled':True,'fps':5,'width':1280,'pre_seconds':5,'post_seconds':10,
                  'buffer_mib':32,'queue_frames':12},
    'storage': {'normal_days':90,'violation_days':365,'original_days':30,
                'annotated_days':30,'report_days':365,'low_space_gib':5,'cleanup_enabled':False},
    'reports': {'daily_enabled':False,'daily_hour':20},
}
LIMITS={'fps':(1,30),'width':(320,1920),'pre_seconds':(0,30),'post_seconds':(0,120),
        'buffer_mib':(4,128),'queue_frames':(2,32),'normal_days':(1,3650),
        'violation_days':(1,3650),'original_days':(1,3650),'annotated_days':(1,3650),
        'report_days':(1,3650),'low_space_gib':(1,1000),'daily_hour':(0,23)}


def load(db):
    settings=deepcopy(DEFAULTS)
    with db.connect() as conn:
        row=conn.execute("SELECT value FROM application_settings WHERE name='phase2.settings'").fetchone()
    if row:
        for section,values in json.loads(row[0]).items():
            if section in settings:settings[section].update(values)
    return settings


def save(db,settings):
    if settings.keys()!=DEFAULTS.keys():raise ValueError('Unknown settings section.')
    for section,values in settings.items():
        if values.keys()!=DEFAULTS[section].keys():raise ValueError('Unknown setting.')
        for key,value in values.items():
            if isinstance(DEFAULTS[section][key],bool):
                if type(value) is not bool:raise ValueError('Expected enabled/disabled.')
            elif type(value) is not int or not LIMITS[key][0]<=value<=LIMITS[key][1]:
                raise ValueError(f'Invalid {key}.')
    previous=load(db)
    with db.connect() as conn:
        conn.execute('INSERT INTO configuration_history VALUES (?,?,?,?)',
            (uuid.uuid4().hex,'phase2.settings',datetime.now().astimezone().isoformat(),json.dumps(previous)))
        conn.execute("INSERT INTO application_settings VALUES ('phase2.settings',?) ON CONFLICT(name) DO UPDATE SET value=excluded.value",(json.dumps(settings),))
