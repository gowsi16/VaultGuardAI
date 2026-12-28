"""Additive migration; legacy aggregate sessions remain readable and unchanged."""
SQL = """
CREATE TABLE zones(id TEXT PRIMARY KEY, name TEXT NOT NULL, enabled INTEGER NOT NULL, config TEXT NOT NULL);
CREATE TABLE zone_transitions(id TEXT PRIMARY KEY, source TEXT REFERENCES zones(id), destination TEXT REFERENCES zones(id), config TEXT NOT NULL);
CREATE TABLE configured_cameras(id TEXT PRIMARY KEY, zone_id TEXT REFERENCES zones(id), config TEXT NOT NULL);
CREATE TABLE detection_regions(id TEXT PRIMARY KEY, camera_id TEXT REFERENCES configured_cameras(id), kind TEXT NOT NULL, config TEXT NOT NULL);
CREATE TABLE employees(id TEXT PRIMARY KEY, name TEXT NOT NULL, active INTEGER NOT NULL, config TEXT NOT NULL);
CREATE TABLE employee_zone_permissions(employee_id TEXT REFERENCES employees(id), zone_id TEXT REFERENCES zones(id), PRIMARY KEY(employee_id,zone_id));
CREATE TABLE rfid_credentials(uid TEXT PRIMARY KEY, employee_id TEXT REFERENCES employees(id), issued TEXT, expires TEXT, revoked INTEGER NOT NULL DEFAULT 0);
CREATE TABLE rfid_readers(id TEXT PRIMARY KEY, zone_id TEXT REFERENCES zones(id), config TEXT NOT NULL);
CREATE TABLE rules(id TEXT PRIMARY KEY, zone_id TEXT REFERENCES zones(id), version INTEGER NOT NULL, config TEXT NOT NULL);
CREATE TABLE rule_versions(rule_id TEXT REFERENCES rules(id), version INTEGER NOT NULL, time TEXT NOT NULL, config TEXT NOT NULL, PRIMARY KEY(rule_id,version));
CREATE TABLE journeys(id TEXT PRIMARY KEY, created TEXT NOT NULL, zone_id TEXT REFERENCES zones(id), employee_id TEXT REFERENCES employees(id), credential TEXT REFERENCES rfid_credentials(uid), verification TEXT NOT NULL, location TEXT NOT NULL, tracking TEXT NOT NULL, review INTEGER NOT NULL DEFAULT 0, simulated INTEGER NOT NULL DEFAULT 0);
CREATE TABLE tracking_events(id TEXT PRIMARY KEY, journey_id TEXT REFERENCES journeys(id), camera_id TEXT, local_id TEXT, time TEXT NOT NULL, event TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX tracking_journey ON tracking_events(journey_id,time);
CREATE TABLE rfid_reads(id TEXT PRIMARY KEY, reader_id TEXT REFERENCES rfid_readers(id), uid TEXT NOT NULL, time TEXT NOT NULL, status TEXT NOT NULL, payload TEXT NOT NULL);
CREATE INDEX reads_time ON rfid_reads(time);
CREATE TABLE credential_associations(id TEXT PRIMARY KEY, journey_id TEXT REFERENCES journeys(id), uid TEXT REFERENCES rfid_credentials(uid), time TEXT NOT NULL, status TEXT NOT NULL, actor TEXT, reason TEXT);
CREATE TABLE visits(id TEXT PRIMARY KEY, journey_id TEXT NOT NULL REFERENCES journeys(id), zone_id TEXT REFERENCES zones(id), camera_id TEXT NOT NULL, entry TEXT NOT NULL, exit TEXT, dwell REAL, status TEXT NOT NULL, compliance TEXT NOT NULL, verification TEXT NOT NULL, employee_id TEXT REFERENCES employees(id), credential TEXT REFERENCES rfid_credentials(uid), review INTEGER NOT NULL DEFAULT 0);
CREATE UNIQUE INDEX active_journey_visit ON visits(journey_id,zone_id) WHERE exit IS NULL;
CREATE INDEX visits_entry ON visits(entry);
CREATE TABLE occupancy_events(id TEXT PRIMARY KEY, visit_id TEXT REFERENCES visits(id), zone_id TEXT REFERENCES zones(id), journey_id TEXT REFERENCES journeys(id), time TEXT NOT NULL, direction TEXT NOT NULL);
CREATE TABLE evidence_records(id TEXT PRIMARY KEY, journey_id TEXT REFERENCES journeys(id), visit_id TEXT REFERENCES visits(id), time TEXT NOT NULL, kind TEXT NOT NULL, path TEXT NOT NULL, available INTEGER NOT NULL DEFAULT 1);
CREATE TABLE violations(id TEXT PRIMARY KEY, time TEXT NOT NULL, zone_id TEXT, camera_id TEXT, journey_id TEXT REFERENCES journeys(id), visit_id TEXT REFERENCES visits(id), rule_id TEXT, rule_version INTEGER, severity TEXT NOT NULL, expected TEXT NOT NULL, actual TEXT NOT NULL, status TEXT NOT NULL, remarks TEXT NOT NULL DEFAULT '', FOREIGN KEY(rule_id,rule_version) REFERENCES rule_versions(rule_id,version));
CREATE INDEX violations_journey ON violations(journey_id,time);
CREATE TABLE rule_evaluations(id TEXT PRIMARY KEY, time TEXT NOT NULL, rule_id TEXT, rule_version INTEGER, journey_id TEXT, matched INTEGER NOT NULL, context TEXT NOT NULL, FOREIGN KEY(rule_id,rule_version) REFERENCES rule_versions(rule_id,version));
CREATE TABLE rule_latches(key TEXT PRIMARY KEY, since TEXT NOT NULL, fired TEXT);
"""
