from flask import render_template, request, redirect, url_for, flash, send_file, current_app, Response
from flask_login import login_required
from datetime import date, datetime, timedelta
from sqlalchemy import or_, cast, String
from . import members
from src.models import db, Member, Plan, Transaction, Measurement, Attendance
from src.utils.helpers import send_telegram_alert, generate_invoice_number, allowed_file
import os

# --- HELPER: Logic to process member data for display ---
def get_processed_members(query_obj, limit=None):
    if limit:
        members_data = query_obj.limit(limit).all()
    else:
        members_data = query_obj.all()
        
    today = date.today()
    results = []
    
    for member, plan in members_data:
        days_left = 999 
        if member.expiry_date:
            days_left = (member.expiry_date - today).days
            
        results.append({
            'id': member.id,
            'name': member.name,
            'phone': member.phone,
            'email': member.email,
            'plan_name': plan.name if plan else 'No Plan',
            'plan_price': member.plan_price_at_join or (plan.price if plan else 0),
            'join_date': member.join_date,
            'expiry_date': member.expiry_date,
            'status': member.status,
            'photo_path': member.photo_path,
            'days_left': days_left
        })
    return results

@members.route('/')
@login_required
def list_members():
    # Standard Load (Page 1)
    page = request.args.get('page', 1, type=int)
    per_page = 10 
    
    query = db.session.query(Member, Plan).outerjoin(Plan).order_by(Member.id.desc())
    pagination = query.paginate(page=page, per_page=per_page, error_out=False)
    
    # Process just the current page
    today = date.today()
    members_list = []
    for member, plan in pagination.items:
        days_left = 999 
        if member.expiry_date:
            days_left = (member.expiry_date - today).days
        members_list.append({
            'id': member.id,
            'name': member.name,
            'phone': member.phone,
            'email': member.email,
            'plan_name': plan.name if plan else 'No Plan',
            'join_date': member.join_date,
            'expiry_date': member.expiry_date,
            'status': member.status,
            'photo_path': member.photo_path,
            'days_left': days_left
        })
        
    plans = Plan.query.filter_by(is_active=True).all()
    
    return render_template('members.html',
        active_page='members',
        members=members_list,
        pagination=pagination,
        plans=plans
    )

@members.route('/live_search')
@login_required
def live_search():
    q = request.args.get('q', '').strip()
    
    query = db.session.query(Member, Plan).outerjoin(Plan)
    
    if q:
        # SEARCH: ID, Name, Phone, Email
        search_filter = f"%{q}%"
        query = query.filter(
            or_(
                Member.name.ilike(search_filter),
                Member.phone.ilike(search_filter),
                Member.email.ilike(search_filter),
                cast(Member.id, String).ilike(search_filter) 
            )
        )
    
    # Always sort newest first
    query = query.order_by(Member.id.desc())
    
    # Process results (Limit to 50 for speed)
    members_list = get_processed_members(query, limit=50)
    plans = Plan.query.filter_by(is_active=True).all()
    
    # Render ONLY the rows
    return render_template('member_rows.html', members=members_list, plans=plans)

@members.route('/new', methods=['GET', 'POST'])
@login_required
def new_member():
    if request.method == 'POST':
        try:
            join_date_str = request.form['join_date']
            join_date = datetime.strptime(join_date_str, '%Y-%m-%d').date()
        except ValueError:
            flash('Invalid Join Date format.', 'error')
            return redirect(url_for('members.new_member'))

        photo_filename = None
        if 'photo' in request.files:
            file = request.files['photo']
            if file and allowed_file(file.filename):
                import secrets
                token = secrets.token_hex(8)
                photo_filename = f"member_{token}.jpg"
                upload_path = os.path.join(current_app.static_folder, 'uploads', 'members')
                os.makedirs(upload_path, exist_ok=True)
                file.save(os.path.join(upload_path, photo_filename))

        plan = Plan.query.get(request.form['plan_id'])
        
        member = Member(
            name=request.form['name'],
            phone=request.form['phone'],
            email=request.form.get('email'),
            address=request.form.get('address'),
            gender=request.form.get('gender'),
            plan_id=plan.id,
            plan_price_at_join=plan.price,
            join_date=join_date,
            expiry_date=join_date + timedelta(days=plan.duration_days),
            emergency_contact_name=request.form.get('emergency_name'),
            emergency_contact_phone=request.form.get('emergency_phone'),
            emergency_contact_relation=request.form.get('emergency_relation'),
            notes=request.form.get('notes'),
            photo_path=photo_filename
        )
        
        if request.form.get('date_of_birth'):
            try:
                member.date_of_birth = datetime.strptime(request.form['date_of_birth'], '%Y-%m-%d').date()
            except:
                pass
        
        db.session.add(member)
        db.session.flush()
        
        transaction = Transaction(
            member_id=member.id,
            plan_id=plan.id,
            amount=plan.price,
            date=join_date, 
            payment_method=request.form.get('payment_method', 'Cash'),
            transaction_type='New Membership',
            invoice_number=generate_invoice_number()
        )
        db.session.add(transaction)
        db.session.commit()
        
        flash(f'Member {member.name} added successfully!', 'success')
        return redirect(url_for('members.list_members'))
    
    plans = Plan.query.filter_by(is_active=True).all()
    return render_template('new_member.html', plans=plans)

@members.route('/view/<int:id>')
@login_required
def view_member(id):
    member = Member.query.get_or_404(id)
    plan = Plan.query.get(member.plan_id) if member.plan_id else None
    all_plans = Plan.query.filter_by(is_active=True).all()
    measurements = Measurement.query.filter_by(member_id=id).order_by(Measurement.date.desc()).limit(10).all()
    recent_attendance = Attendance.query.filter_by(member_id=id).order_by(Attendance.timestamp.desc()).limit(20).all()
    transactions = Transaction.query.filter_by(member_id=id).order_by(Transaction.date.desc()).all()
    
    return render_template('view_member.html',
        active_page='members',
        member=member,
        now=datetime.now,
        plan=plan,
        plans=all_plans,
        measurements=measurements,
        recent_attendance=recent_attendance,
        transactions=transactions
    )

@members.route('/download_card/<int:id>')
@login_required
def download_card(id):
    member = Member.query.get_or_404(id)
    return render_template('id_card.html', member=member)

@members.route('/edit/<int:id>', methods=['POST'])
@login_required
def edit_member(id):
    member = Member.query.get_or_404(id)
    member.name = request.form['name']
    member.phone = request.form['phone']
    member.email = request.form.get('email')
    member.emergency_contact_name = request.form.get('emergency_name')
    member.emergency_contact_phone = request.form.get('emergency_phone')
    db.session.commit()
    flash(f'Profile for {member.name} updated!', 'success')
    return redirect(url_for('members.view_member', id=id))

@members.route('/renew/<int:id>', methods=['POST'])
@login_required
def renew_member(id):
    member = Member.query.get_or_404(id)
    plan = Plan.query.get(request.form['plan_id'])
    today = date.today()
    if member.expiry_date and member.expiry_date > today:
        new_expiry = member.expiry_date + timedelta(days=plan.duration_days)
    else:
        new_expiry = today + timedelta(days=plan.duration_days)
    
    member.plan_id = plan.id
    member.plan_price_at_join = plan.price
    member.expiry_date = new_expiry
    member.status = 'Active'
    
    t = Transaction(
        member_id=id, plan_id=plan.id, amount=plan.price,
        payment_method=request.form.get('payment_method'),
        transaction_type='Renewal', invoice_number=generate_invoice_number()
    )
    db.session.add(t)
    db.session.commit()
    flash(f'Renewed {member.name}!', 'success')
    return redirect(url_for('members.view_member', id=id)) # Redirect to profile to see update

@members.route('/delete/<int:id>', methods=['POST'])
@login_required
def delete_member(id):
    member = Member.query.get_or_404(id)
    db.session.delete(member)
    db.session.commit()
    flash('Member deleted.', 'success')
    return redirect(url_for('members.list_members'))

@members.route('/export')
@login_required
def export_members():
    flash("Export feature coming soon!", "info")
    return redirect(url_for('members.list_members'))

# --- NEW ROUTES ADDED TO FIX TEMPLATE ERRORS ---

@members.route('/toggle_status/<int:id>', methods=['POST'])
@login_required
def toggle_status(id):
    member = Member.query.get_or_404(id)
    if member.status == 'Active':
        member.status = 'Inactive'
        flash(f'Access blocked for {member.name}.', 'warning')
    else:
        member.status = 'Active'
        flash(f'Access restored for {member.name}.', 'success')
    db.session.commit()
    return redirect(url_for('members.view_member', id=id))

@members.route('/add_measurement/<int:id>', methods=['POST'])
@login_required
def add_measurement(id):
    member = Member.query.get_or_404(id)
    try:
        weight = request.form.get('weight')
        body_fat = request.form.get('body_fat')
        
        # Simple validation
        if not weight:
            raise ValueError("Weight is required")

        measurement = Measurement(
            member_id=id,
            weight=float(weight),
            body_fat=float(body_fat) if body_fat else None,
            notes=request.form.get('notes'),
            date=datetime.now()
        )
        db.session.add(measurement)
        db.session.commit()
        flash('Measurement recorded!', 'success')
    except ValueError:
        flash('Invalid measurement values.', 'error')
        
    return redirect(url_for('members.view_member', id=id))

@members.route('/invoice/<int:transaction_id>')
@login_required
def download_invoice(transaction_id):
    transaction = Transaction.query.get_or_404(transaction_id)
    # Renders the invoice template using the transaction data
    return render_template('invoice.html', transaction=transaction, member=transaction.member)