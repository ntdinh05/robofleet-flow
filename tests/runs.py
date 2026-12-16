"""Build small recordings for tests, in the same shape flow/record.py leaves on disk."""
import json
import sqlite3

from rclpy.serialization import serialize_message

START = 1_800_000_000.0  # any fixed wall-clock time


def make_run(folder, messages, nodes=None, graph=None, commit='abc1234'):
    """messages: [(seconds, topic, message)]; nodes: {name: endpoints} running throughout."""
    (folder / 'bag').mkdir(parents=True)
    folder.joinpath('meta.json').write_text(json.dumps({
        'start': START, 'domain': 5, 'commit': commit, 'reason': 'button'}))
    lines = graph if graph is not None else [{'t': START, 'nodes': nodes or {}}]
    folder.joinpath('graph.jsonl').write_text(''.join(json.dumps(g) + '\n' for g in lines))
    db = sqlite3.connect(folder / 'bag' / 'bag_0.db3')
    db.executescript("""
        CREATE TABLE topics(id INTEGER PRIMARY KEY, name TEXT NOT NULL, type TEXT NOT NULL,
            serialization_format TEXT NOT NULL, offered_qos_profiles TEXT NOT NULL);
        CREATE TABLE messages(id INTEGER PRIMARY KEY, topic_id INTEGER NOT NULL,
            timestamp INTEGER NOT NULL, data BLOB NOT NULL);
        CREATE INDEX timestamp_idx ON messages (timestamp ASC);""")
    ids = {}
    for t, topic, message in sorted(messages, key=lambda m: m[0]):
        if topic not in ids:
            package, module = type(message).__module__.split('.')[:2]
            ids[topic] = len(ids) + 1
            db.execute('INSERT INTO topics VALUES (?,?,?,?,?)', (
                ids[topic], topic, f'{package}/{module}/{type(message).__name__}', 'cdr', ''))
        db.execute('INSERT INTO messages(topic_id, timestamp, data) VALUES (?,?,?)', (
            ids[topic], int((START + t) * 1e9), serialize_message(message)))
    db.commit()
    db.close()
    return folder


def every(period, start, end, topic, make):
    n = int(round((end - start) / period))
    return [(start + i * period, topic, make(start + i * period)) for i in range(n)]
