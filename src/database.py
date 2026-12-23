import os
import sqlite3
from datetime import datetime


class BankDatabase:
    def __init__(self, db_path="config/openbankflow.db"):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
        self._create_table()

    def _create_table(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS movements (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    date TEXT NOT NULL,          
                    amount REAL NOT NULL,        
                    subject TEXT,
                    operation TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)
            conn.commit()

    def insert_movement(self, amount, subject, operation, date=None):
        if date is None:
            date = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO movements (date, amount, subject, operation)
                VALUES (?, ?, ?, ?)
            """,
                (date, amount, subject, operation),
            )
            conn.commit()
