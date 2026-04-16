from flask import Blueprint, render_template, redirect, url_for, flash, request, send_file
from flask_login import login_required, current_user
from app import db
from app.models import User, Submission, Reviewer, DeptManager, EvalTask, EvalCycle, AuditLog
from app.routes.manager import update_reviewers
from datetime import datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from io import BytesIO
from werkzeug.security import generate_password_hash
from collections import defaultdict
import os

bp = Blueprint('hr', __name__, url_prefix='/hr')

def hr_or_admin_required(f):
    """装饰器：要求用户是HR或管理员"""
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.role not in ['hr', 'admin']:
            flash('无权访问', 'error')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    """装饰器：要求用户是管理员"""
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.role != 'admin':
            flash('需要管理员权限', 'error')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function

@bp.route('/dashboard')
@login_required
@hr_or_admin_required
def dashboard():
    # 待HR审核
    pending = Submission.query.filter_by(status='pending_hr').all()

    # 已通过
    approved = Submission.query.filter_by(status='approved').order_by(
        Submission.hr_reviewed_at.desc()).all()

    # 待审核用户
    pending_users = User.query.filter_by(account_status='pending').all()

    # 统计
    stats = {
        'total_users': User.query.filter(User.role == 'employee').count(),
        'total_submissions': Submission.query.count(),
        'draft': Submission.query.filter_by(status='draft').count(),
        'pending_manager': Submission.query.filter_by(status='pending_manager').count(),
        'pending_hr': Submission.query.filter_by(status='pending_hr').count(),
        'approved': Submission.query.filter_by(status='approved').count(),
        'rejected': Submission.query.filter(
            Submission.status.in_(['rejected_by_manager', 'rejected_by_hr'])
        ).count(),
        'pending_users': len(pending_users),
    }

    return render_template('hr/dashboard.html', pending=pending, approved=approved, stats=stats)

@bp.route('/review/<int:submission_id>', methods=['GET', 'POST'])
@login_required
@hr_or_admin_required
def review(submission_id):
    submission = Submission.query.get_or_404(submission_id)

    if submission.status != 'pending_hr':
        flash('该提交当前状态不可审核', 'warning')
        return redirect(url_for('hr.dashboard'))

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'approve':
            update_reviewers(submission, request.form, 'hr')
            submission.status = 'approved'
            submission.hr_reviewed_at = datetime.utcnow()
            submission.hr_reviewed_by = current_user.id
            db.session.commit()
            flash('审核通过', 'success')

        elif action == 'reject':
            reason = request.form.get('reject_reason', '').strip()
            reject_to = request.form.get('reject_to', 'employee')

            if not reason:
                flash('请填写驳回原因', 'error')
                return render_template('hr/review.html', submission=submission)

            if reject_to == 'manager':
                submission.status = 'pending_manager'
            else:
                submission.status = 'rejected_by_hr'

            submission.reject_reason = reason
            submission.rejected_by = 'hr'
            submission.hr_reviewed_at = datetime.utcnow()
            submission.hr_reviewed_by = current_user.id
            db.session.commit()
            flash('已驳回', 'success')

        return redirect(url_for('hr.dashboard'))

    return render_template('hr/review.html', submission=submission)

@bp.route('/view/<int:submission_id>')
@login_required
@hr_or_admin_required
def view(submission_id):
    submission = Submission.query.get_or_404(submission_id)
    return render_template('hr/view.html', submission=submission)

@bp.route('/export')
@login_required
@hr_or_admin_required
def export():
    """导出数据为Excel - 与原表格式一致"""
    # 获取所有提交（可选择只导出已通过的）
    status_filter = request.args.get('status', 'all')
    if status_filter == 'approved':
        submissions = Submission.query.filter_by(status='approved').all()
    else:
        submissions = Submission.query.all()

    wb = Workbook()
    ws = wb.active
    ws.title = '360评价关系汇总'

    # 表头样式
    header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True)
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )

    # 表头第一行
    headers_row1 = [
        '评分人姓名', '评分人LDAP', '二级部门', '三级部门', '四级部门', '五级部门', '状态',
        '子表单-需打分同级', '', '子表单-需打分同级主管', '', '子表单-需打分下属', '', '子表单-需打分上级', '',
        '提交状态', '提交时间'
    ]
    # 表头第二行
    headers_row2 = [
        '', '', '', '', '', '', '',
        '需打分同级LDAP', '需打分同级姓名',
        '需打分同级主管LDAP', '需打分同级主管姓名',
        '需打分下属LDAP', '需打分下属姓名',
        '需打分上级LDAP', '需打分上级姓名',
        '', ''
    ]

    ws.append(headers_row1)
    ws.append(headers_row2)

    # 设置表头样式
    for col in range(1, len(headers_row1) + 1):
        for row in [1, 2]:
            cell = ws.cell(row=row, column=col)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal='center', vertical='center')
            cell.border = thin_border

    # 数据
    for sub in submissions:
        user = sub.user
        peer_reviewers = sub.get_peer_reviewers()
        peer_manager_reviewers = sub.get_peer_manager_reviewers()
        subordinate_reviewers = sub.get_subordinate_reviewers()
        superior_reviewers = sub.get_superior_reviewers()

        # 计算需要多少行（取最大值）
        max_rows = max(
            len(peer_reviewers) or 1,
            len(peer_manager_reviewers) or 1,
            len(subordinate_reviewers) or 1,
            len(superior_reviewers) or 1
        )

        for i in range(max_rows):
            row = [
                user.name,
                user.ldap_account,
                user.dept_level2 or '',
                user.dept_level3 or '',
                user.dept_level4 or '',
                user.dept_level5 or '',
                user.status or '在职',
                # 同级
                peer_reviewers[i].reviewer_ldap if i < len(peer_reviewers) else '',
                peer_reviewers[i].reviewer_name if i < len(peer_reviewers) else '',
                # 同级主管
                peer_manager_reviewers[i].reviewer_ldap if i < len(peer_manager_reviewers) else '',
                peer_manager_reviewers[i].reviewer_name if i < len(peer_manager_reviewers) else '',
                # 下属
                subordinate_reviewers[i].reviewer_ldap if i < len(subordinate_reviewers) else '',
                subordinate_reviewers[i].reviewer_name if i < len(subordinate_reviewers) else '',
                # 上级
                superior_reviewers[i].reviewer_ldap if i < len(superior_reviewers) else '',
                superior_reviewers[i].reviewer_name if i < len(superior_reviewers) else '',
                # 状态
                sub.get_status_display() if i == 0 else '',
                sub.submitted_at.strftime('%Y-%m-%d %H:%M') if sub.submitted_at and i == 0 else ''
            ]
            ws.append(row)

    # 调整列宽
    column_widths = [12, 15, 15, 15, 15, 15, 8, 15, 12, 18, 14, 15, 12, 15, 12, 12, 18]
    for i, width in enumerate(column_widths, 1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = width

    # 保存
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f'360评价关系汇总_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename
    )

@bp.route('/all')
@login_required
@hr_or_admin_required
def all_submissions():
    """查看所有提交"""
    # 支持筛选
    status = request.args.get('status', '')
    dept = request.args.get('dept', '')

    # 明确指定join条件，因为Submission有多个外键指向User
    query = Submission.query.join(User, Submission.user_id == User.id)

    if status:
        query = query.filter(Submission.status == status)
    if dept:
        query = query.filter(User.dept_level2.like(f'%{dept}%'))

    submissions = query.order_by(User.dept_level2, User.name).all()

    # 获取所有部门用于筛选
    depts = db.session.query(User.dept_level2).filter(
        User.dept_level2 != '', User.dept_level2 != None
    ).distinct().all()
    depts = [d[0] for d in depts if d[0]]

    return render_template('hr/all.html', submissions=submissions, depts=depts,
                          current_status=status, current_dept=dept)

@bp.route('/users')
@login_required
@hr_or_admin_required
def all_users():
    """查看所有用户"""
    users = User.query.filter(User.role == 'employee').order_by(User.dept_level2, User.name).all()
    return render_template('hr/users.html', users=users)


@bp.route('/pending-users')
@login_required
@hr_or_admin_required
def pending_users():
    """待审核的新用户"""
    users = User.query.filter_by(account_status='pending').order_by(User.created_at.desc()).all()
    return render_template('hr/pending_users.html', users=users)


@bp.route('/approve-user/<int:user_id>', methods=['POST'])
@login_required
@hr_or_admin_required
def approve_user(user_id):
    """审核通过用户"""
    user = User.query.get_or_404(user_id)
    if user.account_status != 'pending':
        flash('该用户不是待审核状态', 'warning')
        return redirect(url_for('hr.pending_users'))

    user.account_status = 'approved'
    db.session.commit()
    flash(f'已通过用户 {user.name} 的注册申请', 'success')
    return redirect(url_for('hr.pending_users'))


@bp.route('/reject-user/<int:user_id>', methods=['POST'])
@login_required
@hr_or_admin_required
def reject_user(user_id):
    """拒绝用户注册"""
    user = User.query.get_or_404(user_id)
    if user.account_status != 'pending':
        flash('该用户不是待审核状态', 'warning')
        return redirect(url_for('hr.pending_users'))

    user.account_status = 'rejected'
    db.session.commit()
    flash(f'已拒绝用户 {user.name} 的注册申请', 'success')
    return redirect(url_for('hr.pending_users'))


@bp.route('/import', methods=['GET', 'POST'])
@login_required
@admin_required
def import_data():
    """导入Excel数据"""
    if request.method == 'POST':
        if 'file' not in request.files:
            flash('请选择文件', 'error')
            return redirect(request.url)

        file = request.files['file']
        if file.filename == '':
            flash('请选择文件', 'error')
            return redirect(request.url)

        if not file.filename.endswith('.xlsx'):
            flash('请上传.xlsx格式的Excel文件', 'error')
            return redirect(request.url)

        sheet_name = request.form.get('sheet_name', '2025.12-评价关系-总')
        clear_old = request.form.get('clear_old') == 'on'

        try:
            # 读取Excel
            wb = load_workbook(file, data_only=True)

            if sheet_name not in wb.sheetnames:
                flash(f'Sheet "{sheet_name}" 不存在，可用的Sheet: {", ".join(wb.sheetnames)}', 'error')
                return render_template('hr/import.html', sheets=wb.sheetnames)

            ws = wb[sheet_name]

            # 解析数据
            users_data, relations = parse_excel_data(ws)

            if not users_data:
                flash('未能从Excel中解析到有效数据', 'error')
                return redirect(request.url)

            # 导入到数据库
            stats = save_import_data(users_data, relations, clear_old)

            flash(f'导入成功！用户: {stats["users"]}，提交记录: {stats["submissions"]}，评分人: {stats["reviewers"]}', 'success')
            return redirect(url_for('hr.dashboard'))

        except Exception as e:
            flash(f'导入失败: {str(e)}', 'error')
            return redirect(request.url)

    return render_template('hr/import.html')


def get_cell_value(row, index):
    """安全获取单元格值"""
    if index < len(row) and row[index]:
        return str(row[index]).strip()
    return ''


def parse_excel_data(ws):
    """解析Excel数据"""
    users_data = {}
    relations = defaultdict(lambda: {
        'peer': [],
        'peer_manager': [],
        'subordinate': [],
        'superior': []
    })

    for row_idx, row in enumerate(ws.iter_rows(min_row=4, values_only=True), 4):
        # 安全获取姓名和LDAP
        name = get_cell_value(row, 1)
        ldap = get_cell_value(row, 2)

        if not ldap or not name:
            continue

        # 收集用户信息
        if ldap not in users_data:
            users_data[ldap] = {
                'name': name,
                'ldap': ldap,
                'dept_level2': get_cell_value(row, 3),
                'dept_level3': get_cell_value(row, 4),
                'dept_level4': get_cell_value(row, 5),
                'dept_level5': get_cell_value(row, 6),
                'status': get_cell_value(row, 7) or '在职'
            }

        # 同级: I(8), J(9)
        peer_ldap = get_cell_value(row, 8)
        peer_name = get_cell_value(row, 9)
        if peer_ldap and peer_name and peer_ldap != ldap:
            rel = {'ldap': peer_ldap, 'name': peer_name}
            if rel not in relations[ldap]['peer']:
                relations[ldap]['peer'].append(rel)

        # 同级主管: O(14), P(15)
        pm_ldap = get_cell_value(row, 14)
        pm_name = get_cell_value(row, 15)
        if pm_ldap and pm_name:
            rel = {'ldap': pm_ldap, 'name': pm_name}
            if rel not in relations[ldap]['peer_manager']:
                relations[ldap]['peer_manager'].append(rel)

        # 下属: U(20), V(21)
        sub_ldap = get_cell_value(row, 20)
        sub_name = get_cell_value(row, 21)
        if sub_ldap and sub_name:
            rel = {'ldap': sub_ldap, 'name': sub_name}
            if rel not in relations[ldap]['subordinate']:
                relations[ldap]['subordinate'].append(rel)

        # 上级: AA(26), AB(27)
        sup_ldap = get_cell_value(row, 26)
        sup_name = get_cell_value(row, 27)
        if sup_ldap and sup_name:
            rel = {'ldap': sup_ldap, 'name': sup_name}
            if rel not in relations[ldap]['superior']:
                relations[ldap]['superior'].append(rel)

    return users_data, relations


def save_import_data(users_data, relations, clear_old=False):
    """保存导入的数据到数据库"""
    stats = {'users': 0, 'submissions': 0, 'reviewers': 0}

    if clear_old:
        # 清除旧的员工数据（保留管理账号）
        Reviewer.query.delete()
        Submission.query.delete()
        User.query.filter(User.role == 'employee').delete()
        db.session.commit()

    # 创建或更新用户
    user_map = {}
    for ldap, info in users_data.items():
        user = User.query.filter_by(ldap_account=ldap).first()
        if not user:
            user = User(
                ldap_account=ldap,
                name=info['name'],
                dept_level2=info['dept_level2'],
                dept_level3=info['dept_level3'],
                dept_level4=info['dept_level4'],
                dept_level5=info['dept_level5'],
                status=info['status'],
                role='employee',
                password=generate_password_hash('123456')
            )
            db.session.add(user)
            stats['users'] += 1
        else:
            # 更新用户信息
            user.name = info['name']
            user.dept_level2 = info['dept_level2']
            user.dept_level3 = info['dept_level3']
            user.dept_level4 = info['dept_level4']
            user.dept_level5 = info['dept_level5']
            user.status = info['status']
        user_map[ldap] = user

    db.session.flush()

    # 创建评价关系
    for ldap, user in user_map.items():
        rel = relations.get(ldap, {})

        has_relations = any([
            rel.get('peer', []),
            rel.get('peer_manager', []),
            rel.get('subordinate', []),
            rel.get('superior', [])
        ])

        if not has_relations:
            continue

        # 检查是否已有提交记录
        submission = Submission.query.filter_by(user_id=user.id).first()
        if not submission:
            submission = Submission(user_id=user.id, status='draft')
            db.session.add(submission)
            db.session.flush()
            stats['submissions'] += 1

            # 添加评分人
            for reviewer_type, reviewers in rel.items():
                for r in reviewers:
                    reviewer = Reviewer(
                        submission_id=submission.id,
                        reviewer_type=reviewer_type,
                        reviewer_name=r['name'],
                        reviewer_ldap=r['ldap'],
                        added_by='import'
                    )
                    db.session.add(reviewer)
                    stats['reviewers'] += 1

    db.session.commit()
    return stats


@bp.route('/dept-managers')
@login_required
@admin_required
def dept_managers():
    """部门审核人配置"""
    assignments = DeptManager.query.all()
    # 允许选择任何用户作为审核人
    managers = User.query.order_by(User.dept_level2, User.name).all()

    # 获取所有部门选项
    depts = {
        2: db.session.query(User.dept_level2).filter(User.dept_level2 != '', User.dept_level2 != None).distinct().all(),
        3: db.session.query(User.dept_level3).filter(User.dept_level3 != '', User.dept_level3 != None).distinct().all(),
        4: db.session.query(User.dept_level4).filter(User.dept_level4 != '', User.dept_level4 != None).distinct().all(),
        5: db.session.query(User.dept_level5).filter(User.dept_level5 != '', User.dept_level5 != None).distinct().all(),
    }
    depts = {k: sorted([d[0] for d in v if d[0]]) for k, v in depts.items()}

    return render_template('hr/dept_managers.html', assignments=assignments, managers=managers, depts=depts)


@bp.route('/dept-managers/add', methods=['POST'])
@login_required
@admin_required
def add_dept_manager():
    """添加部门审核人"""
    manager_id = request.form.get('manager_id', type=int)
    dept_level = request.form.get('dept_level', type=int)
    dept_name = request.form.get('dept_name', '').strip()

    if not manager_id or not dept_level or not dept_name:
        flash('请填写完整信息', 'error')
        return redirect(url_for('hr.dept_managers'))

    # 检查是否已存在
    existing = DeptManager.query.filter_by(
        manager_id=manager_id, dept_level=dept_level, dept_name=dept_name
    ).first()
    if existing:
        flash('该配置已存在', 'warning')
        return redirect(url_for('hr.dept_managers'))

    # 确保用户有manager角色
    user = User.query.get(manager_id)
    if user and user.role == 'employee':
        user.role = 'manager'

    assignment = DeptManager(
        manager_id=manager_id,
        dept_level=dept_level,
        dept_name=dept_name
    )
    db.session.add(assignment)
    db.session.commit()

    flash(f'已添加 {user.name} 为 {dept_name} 的审核人', 'success')
    return redirect(url_for('hr.dept_managers'))


@bp.route('/dept-managers/delete/<int:assignment_id>', methods=['POST'])
@login_required
@admin_required
def delete_dept_manager(assignment_id):
    """删除部门审核人配置"""
    assignment = DeptManager.query.get_or_404(assignment_id)
    manager_name = assignment.manager.name
    dept_name = assignment.dept_name

    db.session.delete(assignment)

    # 检查该用户是否还有其他部门分配，如果没有且角色是manager，考虑是否保留角色
    remaining = DeptManager.query.filter_by(manager_id=assignment.manager_id).count()
    if remaining == 0:
        user = User.query.get(assignment.manager_id)
        if user and user.role == 'manager':
            # 可选：将角色改回employee
            # user.role = 'employee'
            pass

    db.session.commit()

    flash(f'已移除 {manager_name} 对 {dept_name} 的审核权限', 'success')
    return redirect(url_for('hr.dept_managers'))


# ==================== V1.1 新功能：异常人员处理（离职员工） ====================

@bp.route('/abnormal-users')
@login_required
@hr_or_admin_required
def abnormal_users():
    """异常人员处理页面"""
    cycle_id = request.args.get('cycle_id', type=int)

    # 获取所有周期
    cycles = EvalCycle.query.filter(
        EvalCycle.status.in_(['scoring', 'reviewing', 'calibrating'])
    ).order_by(EvalCycle.created_at.desc()).all()

    if not cycle_id and cycles:
        cycle_id = cycles[0].id

    # 获取离职员工（有打分任务的）
    abnormal_list = []
    if cycle_id:
        # 找出离职但有任务的员工
        # 1. 他需要给别人打分的任务（evaluator）
        # 2. 别人给他打分的任务（evaluatee）
        resigned_users = User.query.filter(User.status == '离职').all()

        for user in resigned_users:
            # 他发出的任务（要给别人打分）
            outgoing_tasks = EvalTask.query.filter_by(
                cycle_id=cycle_id,
                evaluator_id=user.id
            ).all()

            # 他收到的任务（别人给他打分）
            incoming_tasks = EvalTask.query.filter_by(
                cycle_id=cycle_id,
                evaluatee_id=user.id
            ).all()

            if outgoing_tasks or incoming_tasks:
                # 统计未完成的
                outgoing_pending = len([t for t in outgoing_tasks if t.status == 'draft'])
                outgoing_completed = len([t for t in outgoing_tasks if t.status != 'draft'])

                abnormal_list.append({
                    'user': user,
                    'outgoing_total': len(outgoing_tasks),
                    'outgoing_pending': outgoing_pending,
                    'outgoing_completed': outgoing_completed,
                    'incoming_total': len(incoming_tasks),
                    'outgoing_tasks': outgoing_tasks,
                    'incoming_tasks': incoming_tasks
                })

    return render_template('hr/abnormal_users.html',
                          cycles=cycles, current_cycle_id=cycle_id,
                          abnormal_list=abnormal_list)


@bp.route('/handle-resignation/<int:user_id>', methods=['POST'])
@login_required
@hr_or_admin_required
def handle_resignation(user_id):
    """处理离职员工的任务"""
    from app.utils import log_audit

    user = User.query.get_or_404(user_id)
    cycle_id = request.form.get('cycle_id', type=int)
    outgoing_action = request.form.get('outgoing_action', 'void')  # void=作废, keep=保留已打分
    incoming_action = request.form.get('incoming_action', 'keep')  # keep=继续有效, void=全部作废

    if not cycle_id:
        flash('请选择考评周期', 'error')
        return redirect(url_for('hr.abnormal_users'))

    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 处理他发出的任务
    outgoing_tasks = EvalTask.query.filter_by(cycle_id=cycle_id, evaluator_id=user_id).all()
    voided_outgoing = 0
    kept_outgoing = 0

    for task in outgoing_tasks:
        if outgoing_action == 'void':
            # 全部作废
            task.status = 'completed'  # 标记为完成（实际无效）
            # 可以添加一个标记字段 is_voided = True
            voided_outgoing += 1
        else:  # keep
            # 保留已打分数据，未打分的作废
            if task.status == 'draft':
                task.status = 'completed'
                voided_outgoing += 1
            else:
                kept_outgoing += 1

    # 处理别人给他的任务
    incoming_tasks = EvalTask.query.filter_by(cycle_id=cycle_id, evaluatee_id=user_id).all()
    voided_incoming = 0
    kept_incoming = 0

    for task in incoming_tasks:
        if incoming_action == 'void':
            task.status = 'completed'
            voided_incoming += 1
        else:  # keep
            kept_incoming += 1

    # 记录审计日志
    log_audit(
        action_type=AuditLog.ACTION_RESIGNATION_HANDLE,
        target_type='User',
        target_id=user_id,
        target_name=user.name,
        before_value=f'离职员工: {user.name}',
        after_value=f'发出任务: 作废{voided_outgoing}/保留{kept_outgoing}; 收到任务: 作废{voided_incoming}/保留{kept_incoming}',
        reason=f'周期: {cycle.name}'
    )

    db.session.commit()

    flash(f'已处理 {user.name} 的任务：发出任务作废{voided_outgoing}个、保留{kept_outgoing}个；收到任务作废{voided_incoming}个、保留{kept_incoming}个', 'success')
    return redirect(url_for('hr.abnormal_users', cycle_id=cycle_id))
