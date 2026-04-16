from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_user, logout_user, login_required, current_user
from werkzeug.security import check_password_hash, generate_password_hash
from app import db
from app.models import User

bp = Blueprint('auth', __name__, url_prefix='/auth')

@bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        ldap_account = request.form.get('ldap_account', '').strip()
        password = request.form.get('password', '')

        if not ldap_account or not password:
            flash('请输入LDAP账号和密码', 'error')
            return render_template('auth/login.html')

        user = User.query.filter_by(ldap_account=ldap_account).first()

        if user is None or not check_password_hash(user.password, password):
            flash('LDAP账号或密码错误', 'error')
            return render_template('auth/login.html')

        # 检查账号审核状态
        if user.account_status == 'pending':
            flash('您的账号正在等待HR审核，请稍后再试', 'warning')
            return render_template('auth/login.html')

        if user.account_status == 'rejected':
            flash('您的注册申请已被拒绝，如有疑问请联系HR', 'error')
            return render_template('auth/login.html')

        login_user(user, remember=True)
        next_page = request.args.get('next')
        if next_page:
            return redirect(next_page)
        return redirect(url_for('index'))

    return render_template('auth/login.html')

@bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash('您已成功退出登录', 'success')
    return redirect(url_for('auth.login'))

@bp.route('/register', methods=['GET', 'POST'])
def register():
    """员工自助注册 - 需要HR审核"""
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    if request.method == 'POST':
        ldap_account = request.form.get('ldap_account', '').strip()
        name = request.form.get('name', '').strip()
        dept_level2 = request.form.get('dept_level2', '').strip()
        dept_level3 = request.form.get('dept_level3', '').strip()
        dept_level4 = request.form.get('dept_level4', '').strip()
        dept_level5 = request.form.get('dept_level5', '').strip()
        password = request.form.get('password', '')
        password2 = request.form.get('password2', '')

        # 验证
        if not all([ldap_account, name, dept_level2, password, password2]):
            flash('请填写所有必填项', 'error')
            return render_template('auth/register.html')

        if password != password2:
            flash('两次输入的密码不一致', 'error')
            return render_template('auth/register.html')

        if User.query.filter_by(ldap_account=ldap_account).first():
            flash('该LDAP账号已被注册', 'error')
            return render_template('auth/register.html')

        # 创建用户（待审核状态）
        user = User(
            ldap_account=ldap_account,
            name=name,
            dept_level2=dept_level2,
            dept_level3=dept_level3,
            dept_level4=dept_level4,
            dept_level5=dept_level5,
            role='employee',
            account_status='pending',  # 待HR审核
            password=generate_password_hash(password)
        )
        db.session.add(user)
        db.session.commit()

        flash('注册申请已提交，请等待HR审核通过后登录', 'success')
        return redirect(url_for('auth.login'))

    return render_template('auth/register.html')


@bp.route('/change-password', methods=['GET', 'POST'])
@login_required
def change_password():
    """修改密码"""
    if request.method == 'POST':
        old_password = request.form.get('old_password', '')
        new_password = request.form.get('new_password', '')
        confirm_password = request.form.get('confirm_password', '')

        # 验证旧密码
        if not check_password_hash(current_user.password, old_password):
            flash('原密码错误', 'error')
            return render_template('auth/change_password.html')

        # 验证新密码
        if not new_password:
            flash('请输入新密码', 'error')
            return render_template('auth/change_password.html')

        if len(new_password) < 6:
            flash('新密码长度不能少于6位', 'error')
            return render_template('auth/change_password.html')

        if new_password != confirm_password:
            flash('两次输入的新密码不一致', 'error')
            return render_template('auth/change_password.html')

        # 更新密码
        current_user.password = generate_password_hash(new_password)
        db.session.commit()

        flash('密码修改成功', 'success')
        return redirect(url_for('index'))

    return render_template('auth/change_password.html')
