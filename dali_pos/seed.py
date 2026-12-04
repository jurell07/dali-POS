"""Run once: python seed.py  (creates users, sample suppliers and sample products)."""
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from db import cursor

USERS = [('admin', 'Panatvakakava19!', 'admin'), ('cashier', 'Panatvakakava19!', 'cashier')]
SUPPLIERS = [('Metro Wholesale', '0917 000 0001'), ('Fresh Farm Co.', '0917 000 0002')]
today = date.today()
PRODUCTS = [  # sku, name, category, price, stock, reorder, expiry
    ('RIC-001', 'Rice 5kg', 'Pantry', 285, 40, 10, None),
    ('SUG-001', 'Sugar 1kg', 'Pantry', 78, 35, 10, None),
    ('OIL-001', 'Cooking Oil 1L', 'Pantry', 95, 30, 10, None),
    ('NOO-001', 'Instant Noodles', 'Pantry', 14, 120, 20, None),
    ('CAN-001', 'Sardines 155g', 'Canned', 24, 80, 15, None),
    ('DRK-001', 'Mineral Water 500ml', 'Drinks', 15, 100, 20, None),
    ('DRK-002', 'Cola 1.5L', 'Drinks', 72, 45, 10, None),
    ('DRK-003', '3-in-1 Coffee', 'Drinks', 8, 150, 30, None),
    ('DAI-001', 'Fresh Milk 1L', 'Dairy', 98, 8, 10, today + timedelta(days=12)),
    ('EGG-001', 'Eggs (tray of 30)', 'Dairy', 255, 20, 5, today + timedelta(days=20)),
    ('VEG-002', 'Tomato 1kg', 'Produce', 90, 6, 8, today + timedelta(days=4)),
    ('HOM-001', 'Dish Soap 500ml', 'Household', 62, 28, 8, None),
]

with cursor(commit=True) as cur:
    for username, password, role in USERS:
        cur.execute(
            'INSERT INTO users (username, password_hash, role) VALUES (%s, %s, %s) '
            'ON CONFLICT (username) DO NOTHING',
            (username, generate_password_hash(password), role))
    for name, contact in SUPPLIERS:
        cur.execute('INSERT INTO suppliers (name, contact) VALUES (%s, %s) '
                    'ON CONFLICT (name) DO NOTHING', (name, contact))
    for row in PRODUCTS:
        cur.execute(
            'INSERT INTO products (sku, name, category, price, stock, reorder, expiry) '
            'VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (sku) DO NOTHING', row)
print('Seed complete: users, suppliers and sample products are ready.')
