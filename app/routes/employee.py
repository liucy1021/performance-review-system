from flask import Blueprint, render_template, redirect, url_for, flash, request
from flask_login import login_required, current_user
from app import db
from app.models import Submission, Reviewer
from datetime import datetime

bp = Blueprint('employee', __name__, url_prefix='/employee')

@bp.route('/dashboard')
@login_required
def dashboard():
    # 获取当前用户的最新提交
    submission = Submission.query.filter_by(user_id=current_user.id).order_by(
        Submission.created_at.desc()).first()
    return render_template('employee/dashboard.html', submission=submission)

@bp.route('/submit', methods=['GET', 'POST'])
@login_required
def submit():
    # 获取现有提交
    submission = Submission.query.filter_by(user_id=current_user.id).order_by(
        Submission.created_at.desc()).first()

    # 如果已提交且未被驳回，不能再编辑
    if submission and submission.status not in ['draft', 'rejected_by_manager', 'rejected_by_hr']:
        flash('您已提交，当前状态不允许编辑', 'warning')
        return redirect(url_for('employee.dashboard'))

    if request.method == 'POST':
        action = request.form.get('action')

        # 创建或更新提交
        if not submission:
            submission = Submission(user_id=current_user.id, status='draft')
            db.session.add(submission)
            db.session.flush()

        # 清除旧的评分人（仅员工添加的，保留导入的让员工可以修改）
        Reviewer.query.filter_by(submission_id=submission.id).delete()

        # 添加各类评分人
        reviewer_types = ['peer', 'peer_manager', 'subordinate', 'superior']
        for rtype in reviewer_types:
            names = request.form.getlist(f'{rtype}_name[]')
            ldaps = request.form.getlist(f'{rtype}_ldap[]')

            for i, name in enumerate(names):
                if name.strip():
                    reviewer = Reviewer(
                        submission_id=submission.id,
                        reviewer_type=rtype,
                        reviewer_name=name.strip(),
                        reviewer_ldap=ldaps[i].strip() if i < len(ldaps) else '',
                        added_by='employee'
                    )
                    db.session.add(reviewer)

        if action == 'submit':
            # 验证必填：只有上级是必填
            superior_names = request.form.getlist('superior_name[]')

            if not any(n.strip() for n in superior_names):
                flash('请至少填写一位需打分上级', 'error')
                db.session.rollback()
                return render_template('employee/submit.html', submission=submission)

            submission.status = 'pending_manager'
            submission.submitted_at = datetime.utcnow()
            submission.reject_reason = None
            submission.rejected_by = None
            flash('提交成功，等待上级审核', 'success')
        else:
            submission.status = 'draft'
            flash('已保存', 'success')

        db.session.commit()
        return redirect(url_for('employee.dashboard'))

    return render_template('employee/submit.html', submission=submission)

@bp.route('/view/<int:submission_id>')
@login_required
def view(submission_id):
    submission = Submission.query.get_or_404(submission_id)
    if submission.user_id != current_user.id and current_user.role not in ['admin', 'hr']:
        flash('无权查看', 'error')
        return redirect(url_for('employee.dashboard'))
    return render_template('employee/view.html', submission=submission)
