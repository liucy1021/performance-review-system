from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db
from app.models import User, Submission, Reviewer, DeptManager
from datetime import datetime

bp = Blueprint('manager', __name__, url_prefix='/manager')

def manager_required(f):
    """装饰器：要求用户是上级、HR或管理员"""
    from functools import wraps
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if current_user.role not in ['manager', 'hr', 'admin']:
            flash('无权访问', 'error')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated_function


def get_manager_dept_filter():
    """获取当前管理员负责的部门过滤条件"""
    if current_user.role in ['hr', 'admin']:
        return None  # HR和管理员可以看到所有

    # 获取该管理员负责的部门
    dept_assignments = DeptManager.query.filter_by(manager_id=current_user.id).all()
    if not dept_assignments:
        return []  # 没有分配部门，返回空列表表示无权限

    return dept_assignments


def filter_submissions_by_dept(query, dept_assignments):
    """根据部门分配过滤提交"""
    if dept_assignments is None:
        return query  # HR/admin 不过滤

    if not dept_assignments:
        return query.filter(Submission.id == -1)  # 无权限，返回空

    # 构建部门过滤条件
    from sqlalchemy import or_
    conditions = []
    for da in dept_assignments:
        if da.dept_level == 2:
            conditions.append(User.dept_level2 == da.dept_name)
        elif da.dept_level == 3:
            conditions.append(User.dept_level3 == da.dept_name)
        elif da.dept_level == 4:
            conditions.append(User.dept_level4 == da.dept_name)
        elif da.dept_level == 5:
            conditions.append(User.dept_level5 == da.dept_name)

    # 明确指定 join 条件，因为 Submission 有多个外键指向 User
    return query.join(User, Submission.user_id == User.id).filter(or_(*conditions))


@bp.route('/dashboard')
@login_required
@manager_required
def dashboard():
    dept_filter = get_manager_dept_filter()

    # 获取待审核的提交
    pending_query = Submission.query.filter_by(status='pending_manager')
    pending = filter_submissions_by_dept(pending_query, dept_filter).all()

    # 已审核的（只显示自己审核的或有权限的）
    if current_user.role in ['hr', 'admin']:
        reviewed = Submission.query.filter(
            Submission.status.in_(['pending_hr', 'approved', 'rejected_by_manager', 'rejected_by_hr'])
        ).order_by(Submission.manager_reviewed_at.desc()).limit(50).all()
    else:
        # 普通审核人只看自己审核过的
        reviewed = Submission.query.filter(
            Submission.manager_reviewed_by == current_user.id
        ).order_by(Submission.manager_reviewed_at.desc()).limit(50).all()

    # 获取管理员负责的部门列表（用于显示）
    managed_depts = DeptManager.query.filter_by(manager_id=current_user.id).all() if current_user.role == 'manager' else []

    return render_template('manager/dashboard.html', pending=pending, reviewed=reviewed, managed_depts=managed_depts)

def can_review_submission(submission):
    """检查当前用户是否有权限审核该提交"""
    if current_user.role in ['hr', 'admin']:
        return True

    dept_assignments = DeptManager.query.filter_by(manager_id=current_user.id).all()
    if not dept_assignments:
        return False

    user = submission.user
    for da in dept_assignments:
        if da.dept_level == 2 and user.dept_level2 == da.dept_name:
            return True
        elif da.dept_level == 3 and user.dept_level3 == da.dept_name:
            return True
        elif da.dept_level == 4 and user.dept_level4 == da.dept_name:
            return True
        elif da.dept_level == 5 and user.dept_level5 == da.dept_name:
            return True
    return False


@bp.route('/review/<int:submission_id>', methods=['GET', 'POST'])
@login_required
@manager_required
def review(submission_id):
    submission = Submission.query.get_or_404(submission_id)

    # 检查权限
    if not can_review_submission(submission):
        flash('您没有权限审核该部门的提交', 'error')
        return redirect(url_for('manager.dashboard'))

    if submission.status != 'pending_manager':
        flash('该提交当前状态不可审核', 'warning')
        return redirect(url_for('manager.dashboard'))

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'approve':
            update_reviewers(submission, request.form, 'manager')
            submission.status = 'pending_hr'
            submission.manager_reviewed_at = datetime.utcnow()
            submission.manager_reviewed_by = current_user.id
            db.session.commit()
            flash('审核通过，已提交至HR', 'success')

        elif action == 'reject':
            reason = request.form.get('reject_reason', '').strip()
            if not reason:
                flash('请填写驳回原因', 'error')
                return render_template('manager/review.html', submission=submission)

            submission.status = 'rejected_by_manager'
            submission.reject_reason = reason
            submission.rejected_by = 'manager'
            submission.manager_reviewed_at = datetime.utcnow()
            submission.manager_reviewed_by = current_user.id
            db.session.commit()
            flash('已驳回', 'success')

        return redirect(url_for('manager.dashboard'))

    return render_template('manager/review.html', submission=submission)


def update_reviewers(submission, form, added_by):
    """更新评分人列表"""
    # 获取保留的现有评分人ID
    existing_ids = set()
    for key in form.keys():
        if key.startswith('existing_reviewer_'):
            existing_ids.add(int(key.replace('existing_reviewer_', '')))

    # 删除被移除的评分人
    for reviewer in submission.reviewers.all():
        if reviewer.id not in existing_ids:
            db.session.delete(reviewer)

    # 添加新的评分人（四种类型）
    reviewer_types = ['peer', 'peer_manager', 'subordinate', 'superior']
    for rtype in reviewer_types:
        names = form.getlist(f'new_{rtype}_name[]')
        ldaps = form.getlist(f'new_{rtype}_ldap[]')

        for i, name in enumerate(names):
            if name.strip():
                reviewer = Reviewer(
                    submission_id=submission.id,
                    reviewer_type=rtype,
                    reviewer_name=name.strip(),
                    reviewer_ldap=ldaps[i].strip() if i < len(ldaps) else '',
                    added_by=added_by
                )
                db.session.add(reviewer)
