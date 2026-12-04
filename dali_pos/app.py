import os
from decimal import Decimal, InvalidOperation
from functools import wraps

from flask import Flask, render_template, request, redirect, url_for, session, flash
from psycopg2 import errors
from werkzeug.security import check_password_hash
from flask_socketio import SocketIO
from db import cursor

app = Flask(__name__)
app.secret_key = os.environ.get('with great power comes great responsibility', 'change-this-to-a-long-random-text')

socketio = SocketIO(app, async_mode='threading')

@socketio.on('connect')
def on_connect():
    if 'user' not in session:
        return False 
    
@app.template_filter('peso')
def peso(n):
    return '₱{:,.2f}'.format(n or 0)



def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if 'user' not in session:
            return redirect(url_for('login'))
        return view(*args, **kwargs)
    return wrapped


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if session.get('role') != 'admin':
            flash('Admins only.')
            return redirect(url_for('dashboard'))
        return view(*args, **kwargs)
    return wrapped


def to_decimal(text):
    try:
        return Decimal(str(text).strip())
    except (InvalidOperation, TypeError):
        return None


def log_stock(cur, product_id, sku, change, reason, supplier_id=None):
    cur.execute(
        'INSERT INTO stock_log (product_id, sku, change, reason, username, supplier_id) '
        'VALUES (%s, %s, %s, %s, %s, %s)',
        (product_id, sku, change, reason, session['user'], supplier_id))


@app.route('/')
def home():
    return redirect(url_for('dashboard'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        with cursor() as cur:
            cur.execute('SELECT * FROM users WHERE username = %s',
                        (request.form['username'].strip(),))
            user = cur.fetchone()
        if user and check_password_hash(user['password_hash'], request.form['password']):
            session.clear()
            session['user'] = user['username']
            session['role'] = user['role']
            return redirect(url_for('dashboard'))
        flash('Wrong username or password.')
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('login'))


@app.route('/dashboard')
@login_required
def dashboard():
    with cursor() as cur:
        cur.execute("SELECT COALESCE(SUM(total), 0) AS revenue, COUNT(*) AS n FROM sales "
                    "WHERE NOT voided AND created_at::date = CURRENT_DATE")
        today = cur.fetchone()
        cur.execute(
            "SELECT d::date AS day, COALESCE(SUM(s.total), 0) AS total "
            "FROM generate_series(CURRENT_DATE - 6, CURRENT_DATE, interval '1 day') d "
            "LEFT JOIN sales s ON s.created_at::date = d::date AND NOT s.voided "
            "GROUP BY d ORDER BY d")
        week = cur.fetchall()
        cur.execute("SELECT i.name, SUM(i.qty) AS qty FROM sale_items i "
                    "JOIN sales s ON s.id = i.sale_id WHERE NOT s.voided "
                    "GROUP BY i.name ORDER BY qty DESC LIMIT 5")
        best = cur.fetchall()
        cur.execute('SELECT * FROM products WHERE stock <= reorder ORDER BY stock, name')
        low = cur.fetchall()
        cur.execute("SELECT * FROM products WHERE expiry IS NOT NULL "
                    "AND expiry <= CURRENT_DATE + 30 ORDER BY expiry")
        expiring = cur.fetchall()
    peak = max([float(d['total']) for d in week] + [1.0])
    return render_template('dashboard.html', today=today, week=week, peak=peak,
                           best=best, low=low, expiring=expiring)


def cart_lines():
    cart = session.get('cart', {})
    if not cart:
        return [], Decimal('0')
    with cursor() as cur:
        cur.execute('SELECT * FROM products WHERE id = ANY(%s)', ([int(k) for k in cart],))
        rows = cur.fetchall()
    subtotal = Decimal('0')
    for p in rows:
        p['qty'] = cart[str(p['id'])]
        p['line'] = p['price'] * p['qty']
        subtotal += p['line']
    rows.sort(key=lambda p: p['name'])
    return rows, subtotal


def add_to_cart(product_id, stock):
    cart = dict(session.get('cart', {}))
    key = str(product_id)
    if cart.get(key, 0) < stock:
        cart[key] = cart.get(key, 0) + 1
    else:
        flash('No more stock available for that item.')
    session['cart'] = cart


@app.route('/checkout')
@login_required
def checkout():
    q = request.args.get('q', '').strip()
    with cursor() as cur:
        cur.execute('SELECT * FROM products WHERE name ILIKE %s OR sku ILIKE %s '
                    'ORDER BY name LIMIT 40', (f'%{q}%', f'%{q}%'))
        items = cur.fetchall()
    lines, subtotal = cart_lines()
    disc = session.get('disc', 0)
    total = (subtotal * (100 - disc) / 100).quantize(Decimal('0.01'))
    return render_template('checkout.html', items=items, lines=lines,
                           subtotal=subtotal, disc=disc, total=total, q=q)


@app.route('/cart/add', methods=['POST'])
@login_required
def cart_add():
    with cursor() as cur:
        cur.execute('SELECT id, stock FROM products WHERE id = %s', (request.form['product_id'],))
        p = cur.fetchone()
    if p:
        add_to_cart(p['id'], p['stock'])
    return redirect(url_for('checkout'))


@app.route('/cart/scan', methods=['POST'])
@login_required
def cart_scan():
    code = request.form['code'].strip()
    with cursor() as cur:
        cur.execute('SELECT id, stock FROM products WHERE lower(sku) = lower(%s)', (code,))
        p = cur.fetchone()
        if not p:
            cur.execute('SELECT id, stock FROM products WHERE name ILIKE %s', (f'%{code}%',))
            found = cur.fetchall()
            p = found[0] if len(found) == 1 else None
    if not p:
        flash(f'No single match for "{code}". Pick it from the list.')
        return redirect(url_for('checkout', q=code))
    add_to_cart(p['id'], p['stock'])
    return redirect(url_for('checkout'))


@app.route('/cart/dec', methods=['POST'])
@login_required
def cart_dec():
    cart = dict(session.get('cart', {}))
    key = request.form['product_id']
    if key in cart:
        cart[key] -= 1
        if cart[key] <= 0:
            del cart[key]
    session['cart'] = cart
    return redirect(url_for('checkout'))


@app.route('/cart/clear', methods=['POST'])
@login_required
def cart_clear():
    session['cart'] = {}
    session['disc'] = 0
    return redirect(url_for('checkout'))


@app.route('/cart/discount', methods=['POST'])
@login_required
def cart_discount():
    session['disc'] = 20 if request.form.get('disc') == '20' else 0
    return redirect(url_for('checkout'))


@app.route('/checkout/pay', methods=['POST'])
@login_required
def pay():
    cart = session.get('cart', {})
    if not cart:
        flash('The cart is empty.')
        return redirect(url_for('checkout'))
    cash = to_decimal(request.form.get('cash', ''))
    if cash is None:
        flash('Enter the cash received.')
        return redirect(url_for('checkout'))
    disc = session.get('disc', 0)

    with cursor(commit=True) as cur:
        # FOR UPDATE locks these rows so two cashiers cannot sell the same last item.
        cur.execute('SELECT * FROM products WHERE id = ANY(%s) FOR UPDATE',
                    ([int(k) for k in cart],))
        rows = cur.fetchall()
        if len(rows) != len(cart):
            flash('An item in the cart no longer exists. Clear the cart and try again.')
            return redirect(url_for('checkout'))
        subtotal = Decimal('0')
        for p in rows:
            qty = cart[str(p['id'])]
            if p['stock'] < qty:
                flash(f"Not enough stock for {p['name']} (only {p['stock']} left).")
                return redirect(url_for('checkout'))
            subtotal += p['price'] * qty
        total = (subtotal * (100 - disc) / 100).quantize(Decimal('0.01'))
        if cash < total:
            flash('Cash is less than the total.')
            return redirect(url_for('checkout'))

        cur.execute('INSERT INTO sales (cashier, subtotal, discount_pct, total, cash) '
                    'VALUES (%s, %s, %s, %s, %s) RETURNING id',
                    (session['user'], subtotal, disc, total, cash))
        sale_id = cur.fetchone()['id']
        for p in rows:
            qty = cart[str(p['id'])]
            cur.execute('INSERT INTO sale_items (sale_id, product_id, name, price, qty) '
                        'VALUES (%s, %s, %s, %s, %s)', (sale_id, p['id'], p['name'], p['price'], qty))
            cur.execute('UPDATE products SET stock = stock - %s WHERE id = %s', (qty, p['id']))
            log_stock(cur, p['id'], p['sku'], -qty, f'Sale #{sale_id}')

    session['cart'] = {}
    session['disc'] = 0
    return redirect(url_for('receipt', sale_id=sale_id, new=1))


@app.route('/receipt/<int:sale_id>')
@login_required
def receipt(sale_id):
    with cursor() as cur:
        cur.execute('SELECT * FROM sales WHERE id = %s', (sale_id,))
        sale = cur.fetchone()
        cur.execute('SELECT * FROM sale_items WHERE sale_id = %s ORDER BY id', (sale_id,))
        items = cur.fetchall()
    if not sale:
        flash('Receipt not found.')
        return redirect(url_for('sales'))
    return render_template('receipt.html', sale=sale, items=items, new=request.args.get('new'))


def read_product_form(f):
    price = to_decimal(f.get('price'))
    try:
        stock = int(f.get('stock') or 0)
        reorder = int(f.get('reorder') or 10)
    except ValueError:
        return None
    sku, name = f.get('sku', '').strip(), f.get('name', '').strip()
    if not sku or not name or price is None or price < 0 or stock < 0 or reorder < 0:
        return None
    return dict(sku=sku, name=name, category=f.get('category', '').strip(),
                price=price, stock=stock, reorder=reorder, expiry=f.get('expiry') or None)


@app.route('/products')
@login_required
def products():
    q = request.args.get('q', '').strip()
    with cursor() as cur:
        cur.execute('SELECT * FROM products WHERE name ILIKE %s OR sku ILIKE %s ORDER BY name',
                    (f'%{q}%', f'%{q}%'))
        rows = cur.fetchall()
    return render_template('products.html', products=rows, q=q)


@app.route('/products/add', methods=['POST'])
@login_required
@admin_required
def add_product():
    data = read_product_form(request.form)
    if not data:
        flash('Check the fields: SKU and name are required, and price and stock cannot be negative.')
        return redirect(url_for('products'))
    try:
        with cursor(commit=True) as cur:
            cur.execute('INSERT INTO products (sku, name, category, price, stock, reorder, expiry) '
                        'VALUES (%(sku)s, %(name)s, %(category)s, %(price)s, %(stock)s, %(reorder)s, %(expiry)s) '
                        'RETURNING id', data)
            pid = cur.fetchone()['id']
            if data['stock'] > 0:
                log_stock(cur, pid, data['sku'], data['stock'], 'Opening stock')
        flash('Product added.')
    except errors.UniqueViolation:
        flash('That SKU already exists.')
    return redirect(url_for('products'))


@app.route('/products/<int:pid>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_product(pid):
    with cursor() as cur:
        cur.execute('SELECT * FROM products WHERE id = %s', (pid,))
        product = cur.fetchone()
    if not product:
        flash('Product not found.')
        return redirect(url_for('products'))
    if request.method == 'POST':
        data = read_product_form(request.form)
        if not data:
            flash('Check the fields: price and stock cannot be negative or empty.')
            return redirect(url_for('edit_product', pid=pid))
        try:
            with cursor(commit=True) as cur:
                cur.execute('UPDATE products SET sku=%(sku)s, name=%(name)s, category=%(category)s, '
                            'price=%(price)s, stock=%(stock)s, reorder=%(reorder)s, expiry=%(expiry)s '
                            'WHERE id=%(id)s', dict(data, id=pid))
                if data['stock'] != product['stock']:
                    log_stock(cur, pid, data['sku'], data['stock'] - product['stock'], 'Manual edit')
            flash('Product updated.')
            return redirect(url_for('products'))
        except errors.UniqueViolation:
            flash('That SKU already exists.')
            return redirect(url_for('edit_product', pid=pid))
    return render_template('product_edit.html', p=product)


@app.route('/products/<int:pid>/delete', methods=['POST'])
@login_required
@admin_required
def delete_product(pid):
    with cursor(commit=True) as cur:
        cur.execute('DELETE FROM products WHERE id = %s', (pid,))
    flash('Product deleted. Past sales keep their records.')
    return redirect(url_for('products'))


@app.route('/receive', methods=['GET', 'POST'])
@login_required
@admin_required
def receive():
    if request.method == 'POST':
        f = request.form
        sku = f.get('sku', '').strip()
        try:
            qty = int(f.get('qty', ''))
        except ValueError:
            qty = 0
        if not sku or qty <= 0:
            flash('Enter a SKU and a quantity above 0.')
            return redirect(url_for('receive'))
        supplier_id = f.get('supplier_id') or None
        with cursor(commit=True) as cur:
            cur.execute('SELECT * FROM products WHERE lower(sku) = lower(%s) FOR UPDATE', (sku,))
            p = cur.fetchone()
            if not p:
                price = to_decimal(f.get('price'))
                name = f.get('name', '').strip()
                if not name or price is None or price < 0:
                    flash('New SKU: also enter the item name and price.')
                    return redirect(url_for('receive'))
                cur.execute("INSERT INTO products (sku, name, category, price, stock) "
                            "VALUES (%s, %s, 'General', %s, 0) RETURNING *", (sku, name, price))
                p = cur.fetchone()
            cur.execute('UPDATE products SET stock = stock + %s, expiry = COALESCE(%s::date, expiry) '
                        'WHERE id = %s', (qty, f.get('expiry') or None, p['id']))
            reason = 'Delivery'
            if supplier_id:
                cur.execute('SELECT name FROM suppliers WHERE id = %s', (supplier_id,))
                s = cur.fetchone()
                if s:
                    reason = f"Delivery from {s['name']}"
            log_stock(cur, p['id'], p['sku'], qty, reason, supplier_id)
        flash(f"Added {qty} × {p['name']} to stock.")
        return redirect(url_for('receive'))
    with cursor() as cur:
        cur.execute('SELECT * FROM suppliers ORDER BY name')
        suppliers = cur.fetchall()
        cur.execute("SELECT * FROM stock_log WHERE reason LIKE 'Delivery%' ORDER BY id DESC LIMIT 10")
        recent = cur.fetchall()
    return render_template('receive.html', suppliers=suppliers, recent=recent)


@app.route('/suppliers', methods=['GET', 'POST'])
@login_required
@admin_required
def suppliers():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name:
            flash('Enter the supplier name.')
        else:
            try:
                with cursor(commit=True) as cur:
                    cur.execute('INSERT INTO suppliers (name, contact) VALUES (%s, %s)',
                                (name, request.form.get('contact', '').strip()))
                flash('Supplier added.')
            except errors.UniqueViolation:
                flash('That supplier already exists.')
        return redirect(url_for('suppliers'))
    with cursor() as cur:
        cur.execute('SELECT * FROM suppliers ORDER BY name')
        rows = cur.fetchall()
    return render_template('suppliers.html', suppliers=rows)


@app.route('/suppliers/<int:sid>/delete', methods=['POST'])
@login_required
@admin_required
def delete_supplier(sid):
    with cursor(commit=True) as cur:
        cur.execute('DELETE FROM suppliers WHERE id = %s', (sid,))
    flash('Supplier deleted.')
    return redirect(url_for('suppliers'))


@app.route('/sales')
@login_required
def sales():
    day = request.args.get('day') or None
    with cursor() as cur:
        cur.execute('SELECT COALESCE(%s::date, CURRENT_DATE) AS d', (day,))
        day = cur.fetchone()['d']
        cur.execute('SELECT COALESCE(SUM(total), 0) AS total, COUNT(*) AS n, '
                    'COALESCE(SUM(subtotal - total), 0) AS discounts FROM sales '
                    'WHERE NOT voided AND created_at::date = %s', (day,))
        report = cur.fetchone()
        cur.execute('SELECT i.name, SUM(i.qty) AS qty, SUM(i.qty * i.price) AS amount '
                    'FROM sale_items i JOIN sales s ON s.id = i.sale_id '
                    'WHERE NOT s.voided AND s.created_at::date = %s '
                    'GROUP BY i.name ORDER BY qty DESC', (day,))
        sold = cur.fetchall()
        cur.execute("SELECT s.*, (SELECT string_agg(name || ' ×' || qty, ', ' ORDER BY id) "
                    "FROM sale_items WHERE sale_id = s.id) AS items "
                    "FROM sales s ORDER BY s.id DESC LIMIT 100")
        history = cur.fetchall()
    return render_template('sales.html', day=day, report=report, sold=sold, history=history)


@app.route('/sales/<int:sale_id>/void', methods=['POST'])
@login_required
@admin_required
def void_sale(sale_id):
    with cursor(commit=True) as cur:
        cur.execute('SELECT voided FROM sales WHERE id = %s FOR UPDATE', (sale_id,))
        sale = cur.fetchone()
        if not sale or sale['voided']:
            flash('That sale is already voided or does not exist.')
            return redirect(url_for('sales'))
        cur.execute('UPDATE sales SET voided = TRUE WHERE id = %s', (sale_id,))
        cur.execute('SELECT i.product_id, i.qty, p.sku FROM sale_items i '
                    'JOIN products p ON p.id = i.product_id WHERE i.sale_id = %s', (sale_id,))
        for it in cur.fetchall():
            cur.execute('UPDATE products SET stock = stock + %s WHERE id = %s',
                        (it['qty'], it['product_id']))
            log_stock(cur, it['product_id'], it['sku'], it['qty'], f'Void #{sale_id}')
    flash(f'Sale #{sale_id} voided and its stock returned.')
    return redirect(url_for('sales'))


@app.route('/stock-log')
@login_required
@admin_required
def stock_log():
    with cursor() as cur:
        cur.execute('SELECT * FROM stock_log ORDER BY id DESC LIMIT 200')
        rows = cur.fetchall()
    return render_template('stock_log.html', rows=rows)


if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', debug=False, allow_unsafe_werkzeug=True)