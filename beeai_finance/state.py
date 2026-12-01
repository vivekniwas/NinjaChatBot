import sqlite3
from config import env
from schemas import Intent
class State:
    def __init__(self):
        self.path=env('STATE_DB','conversation.sqlite')
        with sqlite3.connect(self.path) as c: c.execute('CREATE TABLE IF NOT EXISTS state (id TEXT PRIMARY KEY, payload TEXT NOT NULL)')
    def get(self,key):
        with sqlite3.connect(self.path) as c: row=c.execute('SELECT payload FROM state WHERE id=?',(key,)).fetchone()
        return Intent.model_validate_json(row[0]) if row else Intent()
    def save(self,key,intent):
        with sqlite3.connect(self.path) as c: c.execute('INSERT INTO state VALUES (?,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload',(key,intent.model_dump_json()))
