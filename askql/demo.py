"""Create a small sample SQLite database so the project works out of the box."""
from __future__ import annotations

import random
import sqlite3
from pathlib import Path

DEPARTMENTS = [("Engineering", "Chennai"), ("Sales", "Mumbai"), ("HR", "Delhi"), ("Finance", "Bengaluru")]
FIRST = ["Aarav", "Divya", "Karthik", "Meena", "Rohan", "Sneha", "Vikram", "Anjali", "Suresh", "Priya",
         "Arjun", "Kavya", "Manoj", "Lakshmi", "Harish", "Nithya", "Ravi", "Swathi", "Devender", "Isha"]
CITIES = ["Chennai", "Mumbai", "Delhi", "Bengaluru", "Villupuram"]
STATUSES = ["pending", "shipped", "delivered", "cancelled"]


def create_demo_db(path: str = "demo.db", seed: int = 7) -> str:
    p = Path(path)
    if p.exists():
        p.unlink()
    rnd = random.Random(seed)
    conn = sqlite3.connect(p)
    conn.executescript(
        """
        CREATE TABLE departments (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, location TEXT);
        CREATE TABLE employees (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL,
            department_id INTEGER REFERENCES departments(id),
            salary REAL, city TEXT, hire_date TEXT);
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT, phone TEXT, city TEXT);
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            employee_id INTEGER REFERENCES employees(id),
            customer TEXT, amount REAL, status TEXT, order_date TEXT);
        """
    )
    conn.executemany("INSERT INTO departments(name, location) VALUES (?,?)", DEPARTMENTS)
    for i, name in enumerate(FIRST, 1):
        conn.execute(
            "INSERT INTO employees(name, department_id, salary, city, hire_date) VALUES (?,?,?,?,?)",
            (name, rnd.randint(1, 4), rnd.randrange(30000, 120000, 500), rnd.choice(CITIES),
             f"20{rnd.randint(15, 25)}-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}"),
        )
    for i in range(1, 13):
        conn.execute(
            "INSERT INTO customers(name, email, phone, city) VALUES (?,?,?,?)",
            (f"Customer {i}", f"customer{i}@example.com", f"9{rnd.randint(10**8, 10**9 - 1)}", rnd.choice(CITIES)),
        )
    for _ in range(60):
        conn.execute(
            "INSERT INTO orders(employee_id, customer, amount, status, order_date) VALUES (?,?,?,?,?)",
            (rnd.randint(1, len(FIRST)), f"Customer {rnd.randint(1, 15)}", round(rnd.uniform(100, 5000), 2),
             rnd.choice(STATUSES), f"2025-{rnd.randint(1, 12):02d}-{rnd.randint(1, 28):02d}"),
        )
    conn.commit()
    conn.close()
    return str(p)


if __name__ == "__main__":
    print("Created", create_demo_db())
