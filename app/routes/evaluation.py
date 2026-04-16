from flask import Blueprint, render_template, redirect, url_for, flash, request, send_file
from flask_login import login_required, current_user
from app import db
from app.models import (User, Submission, Reviewer, EvalCycle, EvalDimension,
                        EvalTask, EvalScore, CalibrationSession, DeptManager, SkillTestScore,
                        DimensionTemplate, EvalResult, Appeal, AuditLog, ReminderLog, Notification)
from datetime import datetime
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
from sqlalchemy import func

bp = Blueprint('evaluation', __name__, url_prefix='/eval')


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


# ==================== 考评周期管理（管理员） ====================

@bp.route('/cycles')
@login_required
@admin_required
def cycles():
    """考评周期列表"""
    cycles = EvalCycle.query.order_by(EvalCycle.created_at.desc()).all()
    return render_template('evaluation/cycles.html', cycles=cycles)


@bp.route('/cycles/create', methods=['GET', 'POST'])
@login_required
@admin_required
def create_cycle():
    """创建考评周期"""
    templates = DimensionTemplate.query.order_by(DimensionTemplate.is_default.desc(), DimensionTemplate.name).all()

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        start_date = request.form.get('start_date')
        end_date = request.form.get('end_date')
        require_relation_review = request.form.get('require_relation_review') == 'on'
        template_id = request.form.get('template_id', type=int)

        if not all([name, start_date, end_date]):
            flash('请填写完整信息', 'error')
            return render_template('evaluation/cycle_form.html', templates=templates)

        # 获取权重配置
        def get_weight(name, default):
            try:
                return float(request.form.get(name, default)) / 100
            except (ValueError, TypeError):
                return default / 100

        cycle = EvalCycle(
            name=name,
            start_date=datetime.strptime(start_date, '%Y-%m-%d').date(),
            end_date=datetime.strptime(end_date, '%Y-%m-%d').date(),
            require_relation_review=require_relation_review,
            created_by=current_user.id,
            status='draft',
            # 普通员工权重
            weight_skill_test=get_weight('weight_skill_test', 30),
            weight_superior=get_weight('weight_superior', 50),
            weight_peer=get_weight('weight_peer', 20),
            # 管理者权重
            weight_mgr_skill_test=get_weight('weight_mgr_skill_test', 30),
            weight_mgr_superior=get_weight('weight_mgr_superior', 50),
            weight_mgr_peer=get_weight('weight_mgr_peer', 5),
            weight_mgr_subordinate=get_weight('weight_mgr_subordinate', 15),
        )
        db.session.add(cycle)
        db.session.flush()

        # 如果选择了模板，自动应用维度
        if template_id:
            template = DimensionTemplate.query.get(template_id)
            if template:
                for dim_data in template.get_dimensions():
                    dim = EvalDimension(
                        cycle_id=cycle.id,
                        relation_type=dim_data.get('relation_type', 'all'),
                        name=dim_data.get('name', ''),
                        description=dim_data.get('description', ''),
                        weight=dim_data.get('weight', 1.0),
                        sort_order=dim_data.get('sort_order', 0)
                    )
                    db.session.add(dim)

        db.session.commit()

        if template_id:
            flash('考评周期创建成功，已应用维度模板', 'success')
            return redirect(url_for('evaluation.view_cycle', cycle_id=cycle.id))
        else:
            flash('考评周期创建成功，请配置考评维度', 'success')
            return redirect(url_for('evaluation.edit_dimensions', cycle_id=cycle.id))

    return render_template('evaluation/cycle_form.html', templates=templates)


@bp.route('/cycles/<int:cycle_id>')
@login_required
@admin_required
def view_cycle(cycle_id):
    """查看考评周期详情"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 统计信息
    stats = {
        'total_tasks': cycle.tasks.count(),
        'draft': cycle.tasks.filter_by(status='draft').count(),
        'submitted': cycle.tasks.filter_by(status='submitted').count(),
        'approved': cycle.tasks.filter_by(status='approved').count(),
        'calibrated': cycle.tasks.filter_by(status='calibrated').count(),
        'completed': cycle.tasks.filter_by(status='completed').count(),
    }

    # 按部门统计
    dept_stats = db.session.query(
        User.dept_level2,
        func.count(EvalTask.id).label('total'),
        func.sum(db.case((EvalTask.status == 'completed', 1), else_=0)).label('completed')
    ).join(EvalTask, EvalTask.evaluatee_id == User.id
    ).filter(EvalTask.cycle_id == cycle_id
    ).group_by(User.dept_level2).all()

    return render_template('evaluation/cycle_detail.html', cycle=cycle, stats=stats, dept_stats=dept_stats)


@bp.route('/cycles/<int:cycle_id>/dimensions', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_dimensions(cycle_id):
    """编辑考评维度"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if request.method == 'POST':
        # 删除旧维度
        EvalDimension.query.filter_by(cycle_id=cycle_id).delete()

        # 添加新维度
        relation_types = request.form.getlist('relation_type[]')
        names = request.form.getlist('dimension_name[]')
        descriptions = request.form.getlist('dimension_desc[]')
        weights = request.form.getlist('dimension_weight[]')

        for i, name in enumerate(names):
            if name.strip():
                dim = EvalDimension(
                    cycle_id=cycle_id,
                    relation_type=relation_types[i] if i < len(relation_types) else 'all',
                    name=name.strip(),
                    description=descriptions[i].strip() if i < len(descriptions) else '',
                    weight=float(weights[i]) if i < len(weights) and weights[i] else 1.0,
                    sort_order=i
                )
                db.session.add(dim)

        db.session.commit()
        flash('考评维度保存成功', 'success')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    dimensions = cycle.dimensions.order_by(EvalDimension.sort_order).all()
    return render_template('evaluation/dimensions.html', cycle=cycle, dimensions=dimensions)


@bp.route('/cycles/<int:cycle_id>/start', methods=['POST'])
@login_required
@admin_required
def start_cycle(cycle_id):
    """启动考评周期 - 生成考评任务"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if cycle.status != 'draft':
        flash('只有草稿状态的考评周期可以启动', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 检查是否有维度
    if cycle.dimensions.count() == 0:
        flash('请先配置考评维度', 'error')
        return redirect(url_for('evaluation.edit_dimensions', cycle_id=cycle_id))

    # 如果需要重新确认评价关系
    if cycle.require_relation_review:
        # 将所有已通过的提交状态改为待确认
        Submission.query.filter_by(status='approved').update({'status': 'pending_manager'})
        db.session.commit()
        cycle.status = 'collecting'
        db.session.commit()
        flash('已开启评价关系确认流程，请等待员工确认后再开始打分', 'success')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 直接生成考评任务
    generate_eval_tasks(cycle)
    cycle.status = 'scoring'
    db.session.commit()

    flash('考评周期已启动，考评任务已生成', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/generate-tasks', methods=['POST'])
@login_required
@admin_required
def generate_tasks(cycle_id):
    """生成考评任务（评价关系确认完成后）"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if cycle.status != 'collecting':
        flash('当前状态不能生成任务', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    generate_eval_tasks(cycle)
    cycle.status = 'scoring'
    db.session.commit()

    flash('考评任务已生成，打分阶段开始', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


def generate_eval_tasks(cycle):
    """根据评价关系生成考评任务"""
    # 获取所有已通过的评价关系
    submissions = Submission.query.filter_by(status='approved').all()

    task_count = 0
    for sub in submissions:
        evaluator = sub.user  # 评分人就是提交评价关系的人

        # 遍历该员工需要打分的所有人
        for reviewer in sub.reviewers.all():
            # 查找被评人的用户记录
            evaluatee = User.query.filter_by(ldap_account=reviewer.reviewer_ldap).first()

            # 如果被评人不在系统中，跳过
            if not evaluatee:
                continue

            # 检查是否已存在该任务
            existing = EvalTask.query.filter_by(
                cycle_id=cycle.id,
                evaluator_id=evaluator.id,
                evaluatee_id=evaluatee.id,
                relation_type=reviewer.reviewer_type
            ).first()

            if not existing:
                task = EvalTask(
                    cycle_id=cycle.id,
                    evaluator_id=evaluator.id,
                    evaluatee_id=evaluatee.id,
                    relation_type=reviewer.reviewer_type,
                    status='draft'
                )
                db.session.add(task)
                task_count += 1

    db.session.commit()
    return task_count


@bp.route('/cycles/<int:cycle_id>/start-calibration', methods=['POST'])
@login_required
@admin_required
def start_calibration(cycle_id):
    """开始校准阶段"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 检查是否所有任务都已审核通过
    pending_count = cycle.tasks.filter(EvalTask.status.in_(['draft', 'submitted'])).count()
    if pending_count > 0:
        flash(f'还有 {pending_count} 个任务未完成审核，无法开始校准', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 创建各部门的校准会议
    depts = db.session.query(User.dept_level2).filter(
        User.dept_level2 != '', User.dept_level2 != None
    ).distinct().all()

    for dept in depts:
        if dept[0]:
            existing = CalibrationSession.query.filter_by(
                cycle_id=cycle_id, dept_name=dept[0]
            ).first()
            if not existing:
                session = CalibrationSession(
                    cycle_id=cycle_id,
                    dept_name=dept[0],
                    status='pending'
                )
                db.session.add(session)

    cycle.status = 'calibrating'
    # 将已审核的任务状态改为校准中
    cycle.tasks.filter_by(status='approved').update({'status': 'calibrating'})
    db.session.commit()

    flash('校准阶段已开始', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/complete', methods=['POST'])
@login_required
@admin_required
def complete_cycle(cycle_id):
    """完成考评周期"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 检查是否所有校准都已确认
    pending = CalibrationSession.query.filter_by(cycle_id=cycle_id).filter(
        CalibrationSession.status != 'confirmed'
    ).count()

    if pending > 0:
        flash(f'还有 {pending} 个部门未完成校准确认', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    cycle.status = 'completed'
    cycle.tasks.update({'status': 'completed'})
    db.session.commit()

    flash('考评周期已完成', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


# ==================== 员工打分 ====================

@bp.route('/my-tasks')
@login_required
def my_tasks():
    """我的考评任务"""
    # 获取当前进行中的考评周期
    active_cycles = EvalCycle.query.filter(
        EvalCycle.status.in_(['scoring', 'reviewing'])
    ).all()

    # 获取我需要打分的任务
    tasks = EvalTask.query.filter(
        EvalTask.evaluator_id == current_user.id,
        EvalTask.status.in_(['draft', 'submitted'])
    ).all()

    return render_template('evaluation/my_tasks.html', tasks=tasks, active_cycles=active_cycles)


@bp.route('/tasks/<int:task_id>/score', methods=['GET', 'POST'])
@login_required
def score_task(task_id):
    """打分页面"""
    task = EvalTask.query.get_or_404(task_id)

    # 检查权限
    if task.evaluator_id != current_user.id:
        flash('无权操作', 'error')
        return redirect(url_for('evaluation.my_tasks'))

    if task.status not in ['draft', 'submitted']:
        flash('该任务当前状态不可编辑', 'warning')
        return redirect(url_for('evaluation.my_tasks'))

    # 获取适用的维度
    dimensions = EvalDimension.query.filter(
        EvalDimension.cycle_id == task.cycle_id,
        db.or_(
            EvalDimension.relation_type == 'all',
            EvalDimension.relation_type == task.relation_type
        )
    ).order_by(EvalDimension.sort_order).all()

    if request.method == 'POST':
        action = request.form.get('action')

        # 保存分数
        for dim in dimensions:
            score_value = request.form.get(f'score_{dim.id}')
            comment = request.form.get(f'comment_{dim.id}', '').strip()

            # 查找或创建分数记录
            score = EvalScore.query.filter_by(task_id=task_id, dimension_id=dim.id).first()
            if not score:
                score = EvalScore(task_id=task_id, dimension_id=dim.id)
                db.session.add(score)

            score.score = int(score_value) if score_value else None
            score.comment = comment

        if action == 'submit':
            # 检查是否所有维度都已打分
            missing = [d for d in dimensions if not request.form.get(f'score_{d.id}')]
            if missing:
                flash('请完成所有维度的打分', 'error')
                db.session.rollback()
                existing_scores = {s.dimension_id: s for s in task.scores.all()}
                return render_template('evaluation/score_form.html', task=task, dimensions=dimensions, existing_scores=existing_scores)

            # 检查1分或5分是否填写了评语
            missing_comments = []
            for dim in dimensions:
                score_value = request.form.get(f'score_{dim.id}')
                comment = request.form.get(f'comment_{dim.id}', '').strip()
                if score_value and int(score_value) in [1, 5] and not comment:
                    missing_comments.append(f'"{dim.name}"打了{score_value}分')

            if missing_comments:
                flash(f'以下维度打了1分或5分，请填写评语说明原因：{", ".join(missing_comments)}', 'error')
                db.session.rollback()
                existing_scores = {s.dimension_id: s for s in task.scores.all()}
                return render_template('evaluation/score_form.html', task=task, dimensions=dimensions, existing_scores=existing_scores)

            task.status = 'submitted'
            task.submitted_at = datetime.utcnow()
            flash('打分已提交，等待审核', 'success')
        else:
            flash('已保存', 'success')

        db.session.commit()
        return redirect(url_for('evaluation.my_tasks'))

    # 获取已有分数
    existing_scores = {s.dimension_id: s for s in task.scores.all()}

    return render_template('evaluation/score_form.html',
                          task=task, dimensions=dimensions, existing_scores=existing_scores)


# ==================== HR/管理员审核打分 ====================

@bp.route('/review-scores')
@login_required
@hr_or_admin_required
def review_scores():
    """审核打分列表 - 仅HR和管理员可审核"""
    # HR和管理员可以看到所有待审核任务
    tasks = EvalTask.query.filter_by(status='submitted').all()
    return render_template('evaluation/review_scores.html', tasks=tasks)


@bp.route('/tasks/<int:task_id>/review', methods=['GET', 'POST'])
@login_required
@hr_or_admin_required
def review_task(task_id):
    """审核打分详情 - 仅HR和管理员可审核"""
    task = EvalTask.query.get_or_404(task_id)

    if task.status != 'submitted':
        flash('该任务当前状态不可审核', 'warning')
        return redirect(url_for('evaluation.review_scores'))

    # 获取维度和分数
    dimensions = EvalDimension.query.filter(
        EvalDimension.cycle_id == task.cycle_id,
        db.or_(
            EvalDimension.relation_type == 'all',
            EvalDimension.relation_type == task.relation_type
        )
    ).order_by(EvalDimension.sort_order).all()

    existing_scores = {s.dimension_id: s for s in task.scores.all()}

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'approve':
            task.status = 'approved'
            task.reviewed_at = datetime.utcnow()
            task.reviewed_by = current_user.id
            db.session.commit()
            flash('审核通过', 'success')

        elif action == 'modify':
            # 直接修改分数
            for dim in dimensions:
                score_value = request.form.get(f'score_{dim.id}')
                comment = request.form.get(f'comment_{dim.id}', '').strip()

                score = existing_scores.get(dim.id)
                if score:
                    score.score = int(score_value) if score_value else score.score
                    score.comment = comment if comment else score.comment

            task.status = 'approved'
            task.reviewed_at = datetime.utcnow()
            task.reviewed_by = current_user.id
            db.session.commit()
            flash('已修改并通过审核', 'success')

        return redirect(url_for('evaluation.review_scores'))

    return render_template('evaluation/review_task.html',
                          task=task, dimensions=dimensions, existing_scores=existing_scores)


# ==================== 校准 ====================

@bp.route('/calibration')
@login_required
def calibration_list():
    """校准会议列表 - HR/管理员看所有，被指定的校准负责人只看自己负责的"""
    if current_user.role in ['hr', 'admin']:
        sessions = CalibrationSession.query.order_by(CalibrationSession.created_at.desc()).all()
    else:
        # 校准负责人只能看到自己被指定的校准会议
        sessions = CalibrationSession.query.filter_by(
            calibrator_id=current_user.id
        ).order_by(CalibrationSession.created_at.desc()).all()

    # 获取所有用户用于指派负责人（HR/admin用）
    all_users = []
    if current_user.role in ['hr', 'admin']:
        all_users = User.query.filter(User.role != 'admin').order_by(User.name).all()

    return render_template('evaluation/calibration_list.html', sessions=sessions, all_users=all_users)


@bp.route('/calibration/<int:session_id>', methods=['GET', 'POST'])
@login_required
def calibration_session(session_id):
    """校准会议详情 - 仅HR/管理员或被指定的校准负责人可访问"""
    session = CalibrationSession.query.get_or_404(session_id)

    # 权限检查：HR/admin或被指定的校准负责人
    if current_user.role not in ['hr', 'admin'] and session.calibrator_id != current_user.id:
        flash('无权访问此校准会议', 'error')
        return redirect(url_for('evaluation.calibration_list'))

    cycle = session.cycle

    # 获取该部门所有被评人的汇总分数
    evaluatees = db.session.query(
        User,
        func.avg(EvalScore.score).label('avg_score')
    ).join(
        EvalTask, EvalTask.evaluatee_id == User.id
    ).join(
        EvalScore, EvalScore.task_id == EvalTask.id
    ).filter(
        EvalTask.cycle_id == cycle.id,
        User.dept_level2 == session.dept_name
    ).group_by(User.id).all()

    # 获取详细的打分记录
    tasks = EvalTask.query.join(
        User, EvalTask.evaluatee_id == User.id
    ).filter(
        EvalTask.cycle_id == cycle.id,
        User.dept_level2 == session.dept_name,
        EvalTask.status.in_(['calibrating', 'calibrated'])
    ).all()

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'start':
            session.status = 'in_progress'
            session.started_at = datetime.utcnow()
            session.started_by = current_user.id
            db.session.commit()
            flash('校准会议已开始', 'success')

        elif action == 'save_calibration':
            # 保存校准分数
            for task in tasks:
                for score in task.scores.all():
                    calibrated = request.form.get(f'calibrated_{score.id}')
                    reason = request.form.get(f'reason_{score.id}', '').strip()

                    if calibrated:
                        score.calibrated_score = int(calibrated)
                        score.calibrated_by = current_user.id
                        score.calibrated_at = datetime.utcnow()
                        score.calibration_reason = reason

                task.status = 'calibrated'

            db.session.commit()
            flash('校准分数已保存', 'success')

        elif action == 'submit':
            session.status = 'submitted'
            session.submitted_at = datetime.utcnow()
            session.notes = request.form.get('notes', '')
            db.session.commit()
            flash('校准结果已提交，等待HR确认', 'success')

        elif action == 'confirm' and current_user.role in ['hr', 'admin']:
            session.status = 'confirmed'
            session.confirmed_at = datetime.utcnow()
            session.confirmed_by = current_user.id
            db.session.commit()
            flash('校准结果已确认', 'success')

        return redirect(url_for('evaluation.calibration_session', session_id=session_id))

    return render_template('evaluation/calibration_session.html',
                          session=session, evaluatees=evaluatees, tasks=tasks)


@bp.route('/calibration/<int:session_id>/assign', methods=['POST'])
@login_required
@hr_or_admin_required
def assign_calibrator(session_id):
    """指定校准负责人 - 仅HR/管理员可操作"""
    session = CalibrationSession.query.get_or_404(session_id)
    calibrator_id = request.form.get('calibrator_id', type=int)

    if calibrator_id:
        user = User.query.get(calibrator_id)
        if user:
            session.calibrator_id = calibrator_id
            db.session.commit()
            flash(f'已指定 {user.name} 为"{session.dept_name}"的校准负责人', 'success')
        else:
            flash('用户不存在', 'error')
    else:
        # 取消指定
        session.calibrator_id = None
        db.session.commit()
        flash('已取消校准负责人指定', 'success')

    return redirect(url_for('evaluation.calibration_list'))


# ==================== HR 汇总查看 ====================

@bp.route('/summary')
@login_required
@hr_or_admin_required
def summary():
    """考评结果汇总"""
    cycle_id = request.args.get('cycle_id', type=int)

    cycles = EvalCycle.query.order_by(EvalCycle.created_at.desc()).all()

    if not cycle_id and cycles:
        cycle_id = cycles[0].id

    summary_data = []
    if cycle_id:
        # 按被评人汇总
        summary_data = db.session.query(
            User,
            func.count(EvalTask.id).label('task_count'),
            func.avg(EvalScore.score).label('avg_score'),
            func.avg(
                db.case((EvalScore.calibrated_score != None, EvalScore.calibrated_score),
                       else_=EvalScore.score)
            ).label('final_avg_score')
        ).join(
            EvalTask, EvalTask.evaluatee_id == User.id
        ).join(
            EvalScore, EvalScore.task_id == EvalTask.id
        ).filter(
            EvalTask.cycle_id == cycle_id
        ).group_by(User.id).order_by(User.dept_level2, User.name).all()

    return render_template('evaluation/summary.html',
                          cycles=cycles, current_cycle_id=cycle_id, summary_data=summary_data)


@bp.route('/summary/<int:user_id>')
@login_required
@hr_or_admin_required
def user_detail(user_id):
    """查看某员工的详细考评结果"""
    user = User.query.get_or_404(user_id)
    cycle_id = request.args.get('cycle_id', type=int)

    # 获取该员工收到的所有评分任务
    tasks = EvalTask.query.filter_by(evaluatee_id=user_id)
    if cycle_id:
        tasks = tasks.filter_by(cycle_id=cycle_id)
    tasks = tasks.all()

    # 按维度汇总
    dimension_summary = {}
    for task in tasks:
        for score in task.scores.all():
            dim_name = score.dimension.name
            if dim_name not in dimension_summary:
                dimension_summary[dim_name] = {'scores': [], 'calibrated': []}
            dimension_summary[dim_name]['scores'].append(score.score)
            if score.calibrated_score:
                dimension_summary[dim_name]['calibrated'].append(score.calibrated_score)

    return render_template('evaluation/user_detail.html',
                          user=user, tasks=tasks, dimension_summary=dimension_summary,
                          cycle_id=cycle_id)


# ==================== 导出 ====================

@bp.route('/export/<int:cycle_id>')
@login_required
@hr_or_admin_required
def export_results(cycle_id):
    """导出考评结果"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    wb = Workbook()

    # Sheet1: 汇总表
    ws1 = wb.active
    ws1.title = '考评结果汇总'

    # 表头样式
    header_fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
    header_font = Font(color='FFFFFF', bold=True)

    # 汇总表头
    headers = ['姓名', 'LDAP', '二级部门', '三级部门', '评分人数', '原始平均分', '校准后平均分']
    for col, header in enumerate(headers, 1):
        cell = ws1.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font

    # 汇总数据
    summary_data = db.session.query(
        User,
        func.count(func.distinct(EvalTask.id)).label('task_count'),
        func.avg(EvalScore.score).label('avg_score'),
        func.avg(
            db.case((EvalScore.calibrated_score != None, EvalScore.calibrated_score),
                   else_=EvalScore.score)
        ).label('final_avg_score')
    ).join(
        EvalTask, EvalTask.evaluatee_id == User.id
    ).join(
        EvalScore, EvalScore.task_id == EvalTask.id
    ).filter(
        EvalTask.cycle_id == cycle_id
    ).group_by(User.id).order_by(User.dept_level2, User.name).all()

    for row_idx, (user, task_count, avg_score, final_avg) in enumerate(summary_data, 2):
        ws1.cell(row=row_idx, column=1, value=user.name)
        ws1.cell(row=row_idx, column=2, value=user.ldap_account)
        ws1.cell(row=row_idx, column=3, value=user.dept_level2)
        ws1.cell(row=row_idx, column=4, value=user.dept_level3)
        ws1.cell(row=row_idx, column=5, value=task_count)
        ws1.cell(row=row_idx, column=6, value=round(avg_score, 2) if avg_score else '')
        ws1.cell(row=row_idx, column=7, value=round(final_avg, 2) if final_avg else '')

    # Sheet2: 详细打分
    ws2 = wb.create_sheet('详细打分记录')

    detail_headers = ['被评人', '被评人LDAP', '部门', '评分人', '评分人LDAP',
                      '关系类型', '维度', '原始分', '校准分', '评语', '状态']
    for col, header in enumerate(detail_headers, 1):
        cell = ws2.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font

    tasks = EvalTask.query.filter_by(cycle_id=cycle_id).all()
    row_idx = 2
    for task in tasks:
        for score in task.scores.all():
            ws2.cell(row=row_idx, column=1, value=task.evaluatee.name)
            ws2.cell(row=row_idx, column=2, value=task.evaluatee.ldap_account)
            ws2.cell(row=row_idx, column=3, value=task.evaluatee.dept_level2)
            ws2.cell(row=row_idx, column=4, value=task.evaluator.name)
            ws2.cell(row=row_idx, column=5, value=task.evaluator.ldap_account)
            ws2.cell(row=row_idx, column=6, value=task.get_relation_type_display())
            ws2.cell(row=row_idx, column=7, value=score.dimension.name)
            ws2.cell(row=row_idx, column=8, value=score.score)
            ws2.cell(row=row_idx, column=9, value=score.calibrated_score or '')
            ws2.cell(row=row_idx, column=10, value=score.comment or '')
            ws2.cell(row=row_idx, column=11, value=task.get_status_display())
            row_idx += 1

    # 调整列宽
    for ws in [ws1, ws2]:
        for col in ws.columns:
            max_length = 0
            col_letter = col[0].column_letter
            for cell in col:
                try:
                    if cell.value:
                        max_length = max(max_length, len(str(cell.value)))
                except:
                    pass
            ws.column_dimensions[col_letter].width = min(max_length + 2, 50)

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f'{cycle.name}_考评结果_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=filename
    )


# ==================== 功底测成绩管理 ====================

@bp.route('/skill-test/<int:cycle_id>')
@login_required
@hr_or_admin_required
def skill_test_list(cycle_id):
    """功底测成绩列表"""
    cycle = EvalCycle.query.get_or_404(cycle_id)
    # 明确指定join条件，因为SkillTestScore有多个外键指向User
    scores = SkillTestScore.query.filter_by(cycle_id=cycle_id).join(
        User, SkillTestScore.user_id == User.id
    ).order_by(User.dept_level2, User.name).all()

    # 获取该周期涉及的所有被评人
    evaluatees = db.session.query(User).join(
        EvalTask, EvalTask.evaluatee_id == User.id
    ).filter(EvalTask.cycle_id == cycle_id).distinct().all()

    # 已导入成绩的用户ID
    imported_user_ids = {s.user_id for s in scores}

    return render_template('evaluation/skill_test_list.html',
                          cycle=cycle, scores=scores, evaluatees=evaluatees,
                          imported_user_ids=imported_user_ids)


@bp.route('/skill-test/<int:cycle_id>/import', methods=['GET', 'POST'])
@login_required
@hr_or_admin_required
def import_skill_test(cycle_id):
    """导入功底测成绩"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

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

        try:
            from openpyxl import load_workbook

            wb = load_workbook(file, data_only=True)
            ws = wb.active

            # 查找LDAP和成绩列
            header_row = list(ws.iter_rows(min_row=1, max_row=1, values_only=True))[0]
            ldap_col = None
            score_col = None

            for i, col in enumerate(header_row):
                if col:
                    col_lower = str(col).lower()
                    if 'ldap' in col_lower:
                        ldap_col = i
                    elif '功底测' in str(col) or '成绩' in str(col) or 'score' in col_lower:
                        score_col = i

            if ldap_col is None:
                flash('未找到LDAP列，请确保Excel中有包含"LDAP"的列标题', 'error')
                return redirect(request.url)

            if score_col is None:
                flash('未找到成绩列，请确保Excel中有包含"功底测"或"成绩"的列标题', 'error')
                return redirect(request.url)

            # 导入数据
            imported = 0
            updated = 0
            skipped = 0

            for row in ws.iter_rows(min_row=2, values_only=True):
                ldap = row[ldap_col] if ldap_col < len(row) else None
                score_value = row[score_col] if score_col < len(row) else None

                if not ldap:
                    continue

                ldap = str(ldap).strip()
                user = User.query.filter_by(ldap_account=ldap).first()

                if not user:
                    skipped += 1
                    continue

                # 解析成绩
                try:
                    if score_value is not None:
                        score_float = float(score_value)
                    else:
                        skipped += 1
                        continue
                except (ValueError, TypeError):
                    skipped += 1
                    continue

                # 查找或创建记录
                existing = SkillTestScore.query.filter_by(
                    cycle_id=cycle_id, user_id=user.id
                ).first()

                if existing:
                    existing.score = score_float
                    existing.imported_at = datetime.utcnow()
                    existing.imported_by = current_user.id
                    updated += 1
                else:
                    new_score = SkillTestScore(
                        cycle_id=cycle_id,
                        user_id=user.id,
                        score=score_float,
                        imported_by=current_user.id
                    )
                    db.session.add(new_score)
                    imported += 1

            db.session.commit()
            flash(f'导入完成！新增 {imported} 条，更新 {updated} 条，跳过 {skipped} 条', 'success')
            return redirect(url_for('evaluation.skill_test_list', cycle_id=cycle_id))

        except Exception as e:
            flash(f'导入失败: {str(e)}', 'error')
            return redirect(request.url)

    return render_template('evaluation/import_skill_test.html', cycle=cycle)


@bp.route('/skill-test/<int:cycle_id>/edit/<int:user_id>', methods=['POST'])
@login_required
@hr_or_admin_required
def edit_skill_test(cycle_id, user_id):
    """编辑单个功底测成绩"""
    score_value = request.form.get('score')

    if not score_value:
        flash('请输入成绩', 'error')
        return redirect(url_for('evaluation.skill_test_list', cycle_id=cycle_id))

    try:
        score_float = float(score_value)
    except ValueError:
        flash('成绩格式不正确', 'error')
        return redirect(url_for('evaluation.skill_test_list', cycle_id=cycle_id))

    existing = SkillTestScore.query.filter_by(cycle_id=cycle_id, user_id=user_id).first()

    if existing:
        existing.score = score_float
        existing.imported_at = datetime.utcnow()
        existing.imported_by = current_user.id
    else:
        new_score = SkillTestScore(
            cycle_id=cycle_id,
            user_id=user_id,
            score=score_float,
            imported_by=current_user.id
        )
        db.session.add(new_score)

    db.session.commit()
    flash('成绩已保存', 'success')
    return redirect(url_for('evaluation.skill_test_list', cycle_id=cycle_id))


# ==================== 绩效计算 ====================

def calculate_final_score(cycle, user_id):
    """
    计算员工的最终绩效得分

    普通员工（无下属评价）：功底测30% + 上级50% + 同级20%
    管理者（有下属评价）：功底测30% + 上级50% + 同级/同级主管5% + 下级15%
    """
    # 获取功底测成绩
    skill_test = SkillTestScore.query.filter_by(cycle_id=cycle.id, user_id=user_id).first()
    skill_score = skill_test.score if skill_test else None

    # 获取360评分任务
    tasks = EvalTask.query.filter_by(cycle_id=cycle.id, evaluatee_id=user_id).all()

    # 按关系类型分组计算平均分
    scores_by_type = {
        'superior': [],
        'peer': [],
        'peer_manager': [],
        'subordinate': []
    }

    for task in tasks:
        for score in task.scores.all():
            final_score = score.calibrated_score if score.calibrated_score else score.score
            if final_score:
                scores_by_type[task.relation_type].append(final_score)

    # 计算各类型平均分
    avg_scores = {}
    for rtype, scores in scores_by_type.items():
        avg_scores[rtype] = sum(scores) / len(scores) if scores else None

    # 判断是否为管理者（有下属评价）
    has_subordinate = len(scores_by_type['subordinate']) > 0

    # 计算加权总分
    if has_subordinate:
        # 管理者权重
        weights = {
            'skill_test': cycle.weight_mgr_skill_test,
            'superior': cycle.weight_mgr_superior,
            'peer': cycle.weight_mgr_peer,  # 同级/同级主管共享
            'subordinate': cycle.weight_mgr_subordinate
        }
        # 合并同级和同级主管
        peer_scores = scores_by_type['peer'] + scores_by_type['peer_manager']
        avg_scores['peer'] = sum(peer_scores) / len(peer_scores) if peer_scores else None
    else:
        # 普通员工权重
        weights = {
            'skill_test': cycle.weight_skill_test,
            'superior': cycle.weight_superior,
            'peer': cycle.weight_peer
        }

    # 计算最终得分
    total_score = 0
    total_weight = 0

    if skill_score is not None:
        total_score += skill_score * weights['skill_test']
        total_weight += weights['skill_test']

    if avg_scores.get('superior') is not None:
        total_score += avg_scores['superior'] * weights['superior']
        total_weight += weights['superior']

    if avg_scores.get('peer') is not None:
        total_score += avg_scores['peer'] * weights['peer']
        total_weight += weights['peer']

    if has_subordinate and avg_scores.get('subordinate') is not None:
        total_score += avg_scores['subordinate'] * weights['subordinate']
        total_weight += weights['subordinate']

    # 归一化（如果权重不满100%）
    final_score = total_score / total_weight if total_weight > 0 else None

    return {
        'skill_score': skill_score,
        'superior_avg': avg_scores.get('superior'),
        'peer_avg': avg_scores.get('peer'),
        'subordinate_avg': avg_scores.get('subordinate'),
        'is_manager': has_subordinate,
        'final_score': round(final_score, 2) if final_score else None,
        'weights': weights
    }


# ==================== 维度模板管理 ====================

@bp.route('/templates')
@login_required
@admin_required
def templates():
    """维度模板列表"""
    templates = DimensionTemplate.query.order_by(DimensionTemplate.is_default.desc(), DimensionTemplate.name).all()
    return render_template('evaluation/templates.html', templates=templates)


@bp.route('/templates/create', methods=['GET', 'POST'])
@login_required
@admin_required
def create_template():
    """创建维度模板"""
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        description = request.form.get('description', '').strip()
        is_default = request.form.get('is_default') == 'on'

        if not name:
            flash('请输入模板名称', 'error')
            return render_template('evaluation/template_form.html')

        # 收集维度数据
        dimensions = []
        relation_types = request.form.getlist('dim_relation_type[]')
        names = request.form.getlist('dim_name[]')
        descriptions = request.form.getlist('dim_description[]')
        weights = request.form.getlist('dim_weight[]')

        for i, dim_name in enumerate(names):
            if dim_name.strip():
                dimensions.append({
                    'relation_type': relation_types[i] if i < len(relation_types) else 'all',
                    'name': dim_name.strip(),
                    'description': descriptions[i].strip() if i < len(descriptions) else '',
                    'weight': float(weights[i]) if i < len(weights) and weights[i] else 1.0,
                    'sort_order': i
                })

        if not dimensions:
            flash('请至少添加一个维度', 'error')
            return render_template('evaluation/template_form.html')

        # 如果设为默认，取消其他默认
        if is_default:
            DimensionTemplate.query.update({'is_default': False})

        template = DimensionTemplate(
            name=name,
            description=description,
            is_default=is_default,
            created_by=current_user.id
        )
        template.set_dimensions(dimensions)
        db.session.add(template)
        db.session.commit()

        flash('维度模板创建成功', 'success')
        return redirect(url_for('evaluation.templates'))

    return render_template('evaluation/template_form.html')


@bp.route('/templates/<int:template_id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_template(template_id):
    """编辑维度模板"""
    template = DimensionTemplate.query.get_or_404(template_id)

    if request.method == 'POST':
        template.name = request.form.get('name', '').strip()
        template.description = request.form.get('description', '').strip()
        is_default = request.form.get('is_default') == 'on'

        if not template.name:
            flash('请输入模板名称', 'error')
            return render_template('evaluation/template_form.html', template=template)

        # 收集维度数据
        dimensions = []
        relation_types = request.form.getlist('dim_relation_type[]')
        names = request.form.getlist('dim_name[]')
        descriptions = request.form.getlist('dim_description[]')
        weights = request.form.getlist('dim_weight[]')

        for i, dim_name in enumerate(names):
            if dim_name.strip():
                dimensions.append({
                    'relation_type': relation_types[i] if i < len(relation_types) else 'all',
                    'name': dim_name.strip(),
                    'description': descriptions[i].strip() if i < len(descriptions) else '',
                    'weight': float(weights[i]) if i < len(weights) and weights[i] else 1.0,
                    'sort_order': i
                })

        # 如果设为默认，取消其他默认
        if is_default and not template.is_default:
            DimensionTemplate.query.filter(DimensionTemplate.id != template_id).update({'is_default': False})
        template.is_default = is_default

        template.set_dimensions(dimensions)
        db.session.commit()

        flash('维度模板更新成功', 'success')
        return redirect(url_for('evaluation.templates'))

    return render_template('evaluation/template_form.html', template=template)


@bp.route('/templates/<int:template_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_template(template_id):
    """删除维度模板"""
    template = DimensionTemplate.query.get_or_404(template_id)
    db.session.delete(template)
    db.session.commit()
    flash('维度模板已删除', 'success')
    return redirect(url_for('evaluation.templates'))


@bp.route('/cycles/<int:cycle_id>/save-as-template', methods=['POST'])
@login_required
@admin_required
def save_cycle_as_template(cycle_id):
    """将考评周期的维度保存为模板"""
    cycle = EvalCycle.query.get_or_404(cycle_id)
    template_name = request.form.get('template_name', '').strip()

    if not template_name:
        template_name = f'{cycle.name} - 维度模板'

    # 获取周期的维度
    dimensions = []
    for dim in cycle.dimensions.order_by(EvalDimension.relation_type, EvalDimension.sort_order).all():
        dimensions.append({
            'relation_type': dim.relation_type,
            'name': dim.name,
            'description': dim.description or '',
            'weight': dim.weight,
            'sort_order': dim.sort_order
        })

    if not dimensions:
        flash('该考评周期没有配置维度', 'error')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    template = DimensionTemplate(
        name=template_name,
        description=f'从考评周期"{cycle.name}"保存',
        created_by=current_user.id
    )
    template.set_dimensions(dimensions)
    db.session.add(template)
    db.session.commit()

    flash(f'已保存为模板: {template_name}', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


# ==================== 考评周期管理增强 ====================

@bp.route('/cycles/<int:cycle_id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit_cycle(cycle_id):
    """编辑考评周期"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if request.method == 'POST':
        cycle.name = request.form.get('name', '').strip()
        start_date = request.form.get('start_date')
        end_date = request.form.get('end_date')

        if not all([cycle.name, start_date, end_date]):
            flash('请填写完整信息', 'error')
            return render_template('evaluation/cycle_edit.html', cycle=cycle)

        cycle.start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
        cycle.end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
        cycle.require_relation_review = request.form.get('require_relation_review') == 'on'

        # 权重配置
        def get_weight(name, default):
            try:
                return float(request.form.get(name, default)) / 100
            except (ValueError, TypeError):
                return default / 100

        cycle.weight_skill_test = get_weight('weight_skill_test', 30)
        cycle.weight_superior = get_weight('weight_superior', 50)
        cycle.weight_peer = get_weight('weight_peer', 20)
        cycle.weight_mgr_skill_test = get_weight('weight_mgr_skill_test', 30)
        cycle.weight_mgr_superior = get_weight('weight_mgr_superior', 50)
        cycle.weight_mgr_peer = get_weight('weight_mgr_peer', 5)
        cycle.weight_mgr_subordinate = get_weight('weight_mgr_subordinate', 15)

        db.session.commit()
        flash('考评周期更新成功', 'success')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    return render_template('evaluation/cycle_edit.html', cycle=cycle)


@bp.route('/cycles/<int:cycle_id>/delete', methods=['POST'])
@login_required
@admin_required
def delete_cycle(cycle_id):
    """删除考评周期"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if cycle.status != 'draft':
        flash('只能删除草稿状态的考评周期', 'error')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 删除关联数据
    EvalDimension.query.filter_by(cycle_id=cycle_id).delete()
    EvalTask.query.filter_by(cycle_id=cycle_id).delete()
    SkillTestScore.query.filter_by(cycle_id=cycle_id).delete()
    CalibrationSession.query.filter_by(cycle_id=cycle_id).delete()

    db.session.delete(cycle)
    db.session.commit()

    flash('考评周期已删除', 'success')
    return redirect(url_for('evaluation.cycles'))


@bp.route('/cycles/<int:cycle_id>/copy', methods=['POST'])
@login_required
@admin_required
def copy_cycle(cycle_id):
    """复制考评周期"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    new_cycle = EvalCycle(
        name=f'{cycle.name} (复制)',
        start_date=cycle.start_date,
        end_date=cycle.end_date,
        status='draft',
        require_relation_review=cycle.require_relation_review,
        weight_skill_test=cycle.weight_skill_test,
        weight_superior=cycle.weight_superior,
        weight_peer=cycle.weight_peer,
        weight_mgr_skill_test=cycle.weight_mgr_skill_test,
        weight_mgr_superior=cycle.weight_mgr_superior,
        weight_mgr_peer=cycle.weight_mgr_peer,
        weight_mgr_subordinate=cycle.weight_mgr_subordinate,
        created_by=current_user.id
    )
    db.session.add(new_cycle)
    db.session.flush()

    # 复制维度
    for dim in cycle.dimensions.all():
        new_dim = EvalDimension(
            cycle_id=new_cycle.id,
            relation_type=dim.relation_type,
            name=dim.name,
            description=dim.description,
            weight=dim.weight,
            sort_order=dim.sort_order
        )
        db.session.add(new_dim)

    db.session.commit()
    flash('考评周期已复制', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=new_cycle.id))


@bp.route('/cycles/<int:cycle_id>/pause', methods=['POST'])
@login_required
@admin_required
def pause_cycle(cycle_id):
    """暂停考评周期"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if cycle.status not in ['scoring', 'reviewing', 'calibrating']:
        flash('当前状态无法暂停', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 保存原状态
    cycle.previous_status = cycle.status
    cycle.status = 'paused'
    db.session.commit()

    flash('考评周期已暂停', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/resume', methods=['POST'])
@login_required
@admin_required
def resume_cycle(cycle_id):
    """恢复考评周期"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if cycle.status != 'paused':
        flash('只能恢复已暂停的考评周期', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 恢复到暂停前的状态
    if hasattr(cycle, 'previous_status') and cycle.previous_status:
        cycle.status = cycle.previous_status
    else:
        cycle.status = 'scoring'
    db.session.commit()

    flash('考评周期已恢复', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/rollback', methods=['POST'])
@login_required
@admin_required
def rollback_cycle(cycle_id):
    """回退考评周期状态"""
    cycle = EvalCycle.query.get_or_404(cycle_id)
    target_status = request.form.get('target_status')

    status_order = ['draft', 'collecting', 'scoring', 'reviewing', 'calibrating', 'completed']

    if target_status not in status_order:
        flash('无效的目标状态', 'error')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    current_index = status_order.index(cycle.status) if cycle.status in status_order else -1
    target_index = status_order.index(target_status)

    if target_index >= current_index:
        flash('只能回退到更早的状态', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 回退状态
    cycle.status = target_status

    # 根据目标状态更新任务状态
    if target_status == 'scoring':
        # 将所有非草稿任务回退到待打分或已提交
        cycle.tasks.filter(EvalTask.status.in_(['approved', 'calibrating', 'calibrated', 'completed'])).update(
            {'status': 'submitted'}, synchronize_session=False
        )
    elif target_status == 'reviewing':
        cycle.tasks.filter(EvalTask.status.in_(['calibrating', 'calibrated', 'completed'])).update(
            {'status': 'approved'}, synchronize_session=False
        )

    db.session.commit()
    flash(f'考评周期已回退到 {cycle.get_status_display()}', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/tasks')
@login_required
@admin_required
def cycle_tasks(cycle_id):
    """查看考评周期所有任务"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 筛选条件
    status_filter = request.args.get('status', '')
    dept_filter = request.args.get('dept', '')
    relation_filter = request.args.get('relation', '')

    query = EvalTask.query.filter_by(cycle_id=cycle_id)

    if status_filter:
        query = query.filter_by(status=status_filter)

    if relation_filter:
        query = query.filter_by(relation_type=relation_filter)

    if dept_filter:
        query = query.join(User, EvalTask.evaluator_id == User.id).filter(User.dept_level2 == dept_filter)

    tasks = query.order_by(EvalTask.status, EvalTask.evaluator_id).all()

    # 获取部门列表
    depts = db.session.query(User.dept_level2).filter(
        User.dept_level2 != '', User.dept_level2 != None
    ).distinct().all()

    return render_template('evaluation/cycle_tasks.html',
                          cycle=cycle, tasks=tasks, depts=depts,
                          status_filter=status_filter,
                          dept_filter=dept_filter,
                          relation_filter=relation_filter)


@bp.route('/cycles/<int:cycle_id>/incomplete-users')
@login_required
@admin_required
def incomplete_users(cycle_id):
    """未完成打分人员名单"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 获取有未完成任务的用户
    subquery = db.session.query(
        EvalTask.evaluator_id,
        func.count(EvalTask.id).label('total_tasks'),
        func.sum(db.case((EvalTask.status == 'draft', 1), else_=0)).label('pending_tasks')
    ).filter(
        EvalTask.cycle_id == cycle_id
    ).group_by(EvalTask.evaluator_id).subquery()

    users = db.session.query(
        User, subquery.c.total_tasks, subquery.c.pending_tasks
    ).join(subquery, User.id == subquery.c.evaluator_id
    ).filter(subquery.c.pending_tasks > 0
    ).order_by(User.dept_level2, User.name).all()

    return render_template('evaluation/incomplete_users.html', cycle=cycle, users=users)


@bp.route('/cycles/<int:cycle_id>/export-incomplete')
@login_required
@admin_required
def export_incomplete(cycle_id):
    """导出未完成人员名单"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    # 获取有未完成任务的用户
    subquery = db.session.query(
        EvalTask.evaluator_id,
        func.count(EvalTask.id).label('total_tasks'),
        func.sum(db.case((EvalTask.status == 'draft', 1), else_=0)).label('pending_tasks')
    ).filter(
        EvalTask.cycle_id == cycle_id
    ).group_by(EvalTask.evaluator_id).subquery()

    users = db.session.query(
        User, subquery.c.total_tasks, subquery.c.pending_tasks
    ).join(subquery, User.id == subquery.c.evaluator_id
    ).filter(subquery.c.pending_tasks > 0
    ).order_by(User.dept_level2, User.name).all()

    # 创建Excel
    wb = Workbook()
    ws = wb.active
    ws.title = '未完成打分人员'

    # 表头
    headers = ['姓名', 'LDAP账号', '部门', '总任务数', '未完成数', '完成率']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True)
        cell.fill = PatternFill(start_color='CCCCCC', fill_type='solid')

    # 数据
    for row, (user, total, pending) in enumerate(users, 2):
        ws.cell(row=row, column=1, value=user.name)
        ws.cell(row=row, column=2, value=user.ldap_account)
        ws.cell(row=row, column=3, value=user.get_full_dept())
        ws.cell(row=row, column=4, value=total)
        ws.cell(row=row, column=5, value=pending)
        completion_rate = ((total - pending) / total * 100) if total > 0 else 0
        ws.cell(row=row, column=6, value=f'{completion_rate:.1f}%')

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'{cycle.name}_未完成人员.xlsx'
    )


@bp.route('/cycles/<int:cycle_id>/batch-approve', methods=['POST'])
@login_required
@admin_required
def batch_approve_tasks(cycle_id):
    """批量审核通过任务"""
    cycle = EvalCycle.query.get_or_404(cycle_id)
    task_ids = request.form.getlist('task_ids[]')

    if not task_ids:
        flash('请选择要审核的任务', 'warning')
        return redirect(url_for('evaluation.cycle_tasks', cycle_id=cycle_id))

    count = EvalTask.query.filter(
        EvalTask.id.in_(task_ids),
        EvalTask.status == 'submitted'
    ).update({'status': 'approved', 'reviewed_at': datetime.utcnow(), 'reviewed_by': current_user.id},
             synchronize_session=False)

    db.session.commit()
    flash(f'已批量审核通过 {count} 个任务', 'success')
    return redirect(url_for('evaluation.cycle_tasks', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/regenerate-tasks', methods=['POST'])
@login_required
@admin_required
def regenerate_tasks(cycle_id):
    """重新生成考评任务"""
    cycle = EvalCycle.query.get_or_404(cycle_id)

    if cycle.status not in ['scoring', 'reviewing']:
        flash('当前状态不能重新生成任务', 'warning')
        return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))

    # 只生成新的任务，不删除已有的
    count = generate_eval_tasks(cycle)

    flash(f'已新增 {count} 个考评任务', 'success')
    return redirect(url_for('evaluation.view_cycle', cycle_id=cycle_id))


# ==================== V1.1 新功能：绩效结果下发 ====================

@bp.route('/cycles/<int:cycle_id>/publish', methods=['GET', 'POST'])
@login_required
@hr_or_admin_required
def publish_results(cycle_id):
    """绩效结果下发管理"""
    from app.utils import log_audit, send_notification

    cycle = EvalCycle.query.get_or_404(cycle_id)

    if request.method == 'POST':
        action = request.form.get('action')

        if action == 'generate':
            # 生成绩效结果
            evaluatees = db.session.query(User).join(
                EvalTask, EvalTask.evaluatee_id == User.id
            ).filter(EvalTask.cycle_id == cycle_id).distinct().all()

            generated = 0
            for user in evaluatees:
                # 检查是否已存在结果
                existing = EvalResult.query.filter_by(cycle_id=cycle_id, user_id=user.id).first()
                if existing:
                    continue

                # 计算最终得分
                score_data = calculate_final_score(cycle, user.id)
                final_score = score_data.get('final_score')

                # 根据分数确定等级
                if final_score is not None:
                    if final_score >= 4.5:
                        grade = 'A'
                    elif final_score >= 3.5:
                        grade = 'B'
                    elif final_score >= 2.5:
                        grade = 'C'
                    elif final_score >= 1.5:
                        grade = 'D'
                    else:
                        grade = 'E'
                else:
                    grade = None

                result = EvalResult(
                    cycle_id=cycle_id,
                    user_id=user.id,
                    final_score=final_score,
                    final_grade=grade,
                    is_published=False
                )
                db.session.add(result)
                generated += 1

            db.session.commit()
            flash(f'已生成 {generated} 条绩效结果', 'success')

        elif action == 'publish':
            # 发布结果给员工
            user_ids = request.form.getlist('user_ids[]')
            if not user_ids:
                # 发布全部
                results = EvalResult.query.filter_by(cycle_id=cycle_id, is_published=False).all()
            else:
                results = EvalResult.query.filter(
                    EvalResult.cycle_id == cycle_id,
                    EvalResult.user_id.in_(user_ids),
                    EvalResult.is_published == False
                ).all()

            published = 0
            for result in results:
                result.is_published = True
                result.published_at = datetime.utcnow()
                result.published_by = current_user.id
                published += 1

                # 发送通知
                send_notification(
                    user_id=result.user_id,
                    notification_type=Notification.TYPE_RESULT_PUBLISHED,
                    title='绩效考评结果已下发',
                    content=f'您在"{cycle.name}"的绩效考评结果已下发，请登录系统查看。',
                    link='/employee/result'
                )

            # 记录审计日志
            log_audit(
                action_type=AuditLog.ACTION_RESULT_PUBLISH,
                target_type='EvalCycle',
                target_id=cycle_id,
                target_name=cycle.name,
                after_value=f'发布{published}条结果',
                reason=request.form.get('publish_reason', '')
            )

            # 更新周期状态
            cycle.result_published = True
            cycle.result_published_at = datetime.utcnow()
            cycle.result_published_by = current_user.id

            db.session.commit()
            flash(f'已发布 {published} 条绩效结果', 'success')

        elif action == 'update_grade':
            # 更新单个员工等级
            result_id = request.form.get('result_id', type=int)
            new_grade = request.form.get('grade', '').strip()
            reason = request.form.get('reason', '').strip()

            result = EvalResult.query.get_or_404(result_id)
            old_grade = result.final_grade
            result.final_grade = new_grade
            result.updated_at = datetime.utcnow()

            # 记录审计日志
            log_audit(
                action_type=AuditLog.ACTION_SCORE_MODIFY,
                target_type='EvalResult',
                target_id=result_id,
                target_name=result.user.name,
                before_value=old_grade,
                after_value=new_grade,
                reason=reason
            )

            db.session.commit()
            flash('绩效等级已更新', 'success')

        return redirect(url_for('evaluation.publish_results', cycle_id=cycle_id))

    # 获取绩效结果列表
    results = db.session.query(EvalResult, User).join(
        User, EvalResult.user_id == User.id
    ).filter(EvalResult.cycle_id == cycle_id
    ).order_by(User.dept_level2, User.name).all()

    return render_template('evaluation/publish_results.html', cycle=cycle, results=results)


# ==================== V1.1 新功能：员工查看绩效结果 ====================

@bp.route('/my-result')
@login_required
def my_result():
    """员工查看自己的绩效结果"""
    # 获取所有已发布给该员工的结果
    results = db.session.query(EvalResult, EvalCycle).join(
        EvalCycle, EvalResult.cycle_id == EvalCycle.id
    ).filter(
        EvalResult.user_id == current_user.id,
        EvalResult.is_published == True
    ).order_by(EvalCycle.end_date.desc()).all()

    return render_template('evaluation/my_result.html', results=results)


# ==================== V1.1 新功能：申诉管理 ====================

@bp.route('/appeal', methods=['GET', 'POST'])
@login_required
def submit_appeal():
    """员工提交申诉"""
    # 获取可申诉的周期（已下发结果的）
    available_results = db.session.query(EvalResult, EvalCycle).join(
        EvalCycle, EvalResult.cycle_id == EvalCycle.id
    ).filter(
        EvalResult.user_id == current_user.id,
        EvalResult.is_published == True
    ).all()

    if request.method == 'POST':
        cycle_id = request.form.get('cycle_id', type=int)
        content = request.form.get('content', '').strip()

        if not cycle_id or not content:
            flash('请选择周期并填写申诉内容', 'error')
            return render_template('evaluation/appeal_form.html', available_results=available_results)

        # 检查是否已有该周期的申诉
        existing = Appeal.query.filter_by(cycle_id=cycle_id, user_id=current_user.id).first()
        if existing:
            flash('您已对该周期提交过申诉，请勿重复提交', 'warning')
            return redirect(url_for('evaluation.my_appeals'))

        appeal = Appeal(
            cycle_id=cycle_id,
            user_id=current_user.id,
            content=content,
            status='pending'
        )
        db.session.add(appeal)
        db.session.commit()

        flash('申诉已提交，HR将尽快处理', 'success')
        return redirect(url_for('evaluation.my_appeals'))

    return render_template('evaluation/appeal_form.html', available_results=available_results)


@bp.route('/my-appeals')
@login_required
def my_appeals():
    """员工查看自己的申诉记录"""
    appeals = Appeal.query.filter_by(user_id=current_user.id).order_by(Appeal.created_at.desc()).all()
    return render_template('evaluation/my_appeals.html', appeals=appeals)


@bp.route('/appeals')
@login_required
@hr_or_admin_required
def appeals_list():
    """HR查看申诉列表"""
    status_filter = request.args.get('status', '')
    query = Appeal.query

    if status_filter:
        query = query.filter_by(status=status_filter)

    appeals = query.order_by(Appeal.created_at.desc()).all()
    return render_template('evaluation/appeals_list.html', appeals=appeals, status_filter=status_filter)


@bp.route('/appeals/<int:appeal_id>/handle', methods=['GET', 'POST'])
@login_required
@hr_or_admin_required
def handle_appeal(appeal_id):
    """HR处理申诉"""
    from app.utils import log_audit, send_notification

    appeal = Appeal.query.get_or_404(appeal_id)

    if request.method == 'POST':
        action = request.form.get('action')
        hr_note = request.form.get('hr_note', '').strip()

        old_status = appeal.status

        if action == 'process':
            appeal.status = 'processing'
        elif action == 'resolve':
            appeal.status = 'resolved'
            appeal.handled_at = datetime.utcnow()
            appeal.handled_by = current_user.id
        elif action == 'reject':
            appeal.status = 'rejected'
            appeal.handled_at = datetime.utcnow()
            appeal.handled_by = current_user.id

        appeal.hr_note = hr_note

        # 记录审计日志
        log_audit(
            action_type=AuditLog.ACTION_APPEAL_HANDLE,
            target_type='Appeal',
            target_id=appeal_id,
            target_name=f'{appeal.user.name}的申诉',
            before_value=old_status,
            after_value=appeal.status,
            reason=hr_note
        )

        # 如果处理完成，发送通知
        if action in ['resolve', 'reject']:
            status_text = '已解决' if action == 'resolve' else '不予受理'
            send_notification(
                user_id=appeal.user_id,
                notification_type=Notification.TYPE_APPEAL_RESULT,
                title=f'申诉处理结果：{status_text}',
                content=f'您对"{appeal.cycle.name}"的申诉已处理，状态：{status_text}。' + (f'备注：{hr_note}' if hr_note else ''),
                link='/eval/my-appeals'
            )

        db.session.commit()
        flash('申诉处理成功', 'success')
        return redirect(url_for('evaluation.appeals_list'))

    return render_template('evaluation/handle_appeal.html', appeal=appeal)


# ==================== V1.1 新功能：催办提醒 ====================

@bp.route('/cycles/<int:cycle_id>/send-reminder', methods=['POST'])
@login_required
@hr_or_admin_required
def send_reminder(cycle_id):
    """发送催办提醒"""
    from app.utils import log_audit, send_notifications_batch, log_reminder

    cycle = EvalCycle.query.get_or_404(cycle_id)
    user_ids = request.form.getlist('user_ids[]')
    reminder_type = request.form.get('reminder_type', 'scoring_reminder')

    if not user_ids:
        flash('请选择要催办的人员', 'warning')
        return redirect(request.referrer or url_for('evaluation.incomplete_users', cycle_id=cycle_id))

    # 获取用户信息
    users = User.query.filter(User.id.in_(user_ids)).all()
    target_users = [{'id': u.id, 'name': u.name} for u in users]

    # 确定催办内容
    if reminder_type == 'scoring_reminder':
        title = '打分催办提醒'
        content = f'请尽快完成"{cycle.name}"的打分任务，截止日期：{cycle.end_date.strftime("%Y-%m-%d")}。'
        link = '/eval/my-tasks'
    else:
        title = '考评提醒'
        content = f'请关注"{cycle.name}"相关事项。'
        link = '/eval/my-tasks'

    # 发送通知
    send_notifications_batch(
        user_ids=user_ids,
        notification_type=Notification.TYPE_SCORING_REMINDER,
        title=title,
        content=content,
        link=link
    )

    # 记录催办日志
    log_reminder(
        cycle_id=cycle_id,
        trigger_type='manual',
        target_users=target_users,
        reminder_type=reminder_type,
        operator_id=current_user.id
    )

    # 记录审计日志
    log_audit(
        action_type=AuditLog.ACTION_REMINDER_SEND,
        target_type='EvalCycle',
        target_id=cycle_id,
        target_name=cycle.name,
        after_value=f'催办{len(user_ids)}人'
    )

    db.session.commit()
    flash(f'已向 {len(user_ids)} 人发送催办提醒', 'success')
    return redirect(request.referrer or url_for('evaluation.incomplete_users', cycle_id=cycle_id))


@bp.route('/cycles/<int:cycle_id>/reminder-logs')
@login_required
@hr_or_admin_required
def reminder_logs(cycle_id):
    """查看催办记录"""
    cycle = EvalCycle.query.get_or_404(cycle_id)
    logs = ReminderLog.query.filter_by(cycle_id=cycle_id).order_by(ReminderLog.sent_at.desc()).all()
    return render_template('evaluation/reminder_logs.html', cycle=cycle, logs=logs)


# ==================== V1.1 新功能：审计日志 ====================

@bp.route('/audit-logs')
@login_required
@admin_required
def audit_logs():
    """查看审计日志"""
    action_filter = request.args.get('action', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')

    query = AuditLog.query

    if action_filter:
        query = query.filter_by(action_type=action_filter)

    if date_from:
        try:
            from_date = datetime.strptime(date_from, '%Y-%m-%d')
            query = query.filter(AuditLog.created_at >= from_date)
        except ValueError:
            pass

    if date_to:
        try:
            to_date = datetime.strptime(date_to, '%Y-%m-%d')
            to_date = to_date.replace(hour=23, minute=59, second=59)
            query = query.filter(AuditLog.created_at <= to_date)
        except ValueError:
            pass

    logs = query.order_by(AuditLog.created_at.desc()).limit(500).all()

    # 获取操作类型列表
    action_types = [
        ('score_modify', 'HR修改打分'),
        ('calibration', '校准调整'),
        ('skill_import', '功底测导入'),
        ('skill_modify', '功底测修改'),
        ('relation_reject', '评价关系驳回'),
        ('reminder_send', '发送催办'),
        ('result_publish', '结果下发'),
        ('resignation_handle', '离职处理'),
        ('appeal_handle', '申诉处理')
    ]

    return render_template('evaluation/audit_logs.html',
                          logs=logs, action_types=action_types,
                          action_filter=action_filter,
                          date_from=date_from, date_to=date_to)


@bp.route('/audit-logs/export')
@login_required
@admin_required
def export_audit_logs():
    """导出审计日志"""
    action_filter = request.args.get('action', '')
    date_from = request.args.get('date_from', '')
    date_to = request.args.get('date_to', '')

    query = AuditLog.query

    if action_filter:
        query = query.filter_by(action_type=action_filter)

    if date_from:
        try:
            from_date = datetime.strptime(date_from, '%Y-%m-%d')
            query = query.filter(AuditLog.created_at >= from_date)
        except ValueError:
            pass

    if date_to:
        try:
            to_date = datetime.strptime(date_to, '%Y-%m-%d')
            to_date = to_date.replace(hour=23, minute=59, second=59)
            query = query.filter(AuditLog.created_at <= to_date)
        except ValueError:
            pass

    logs = query.order_by(AuditLog.created_at.desc()).all()

    wb = Workbook()
    ws = wb.active
    ws.title = '操作审计日志'

    headers = ['时间', '操作人', '操作类型', '操作对象', '修改前', '修改后', '原因', 'IP地址']
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True)
        cell.fill = PatternFill(start_color='4472C4', end_color='4472C4', fill_type='solid')
        cell.font = Font(color='FFFFFF', bold=True)

    for row, log in enumerate(logs, 2):
        ws.cell(row=row, column=1, value=log.created_at.strftime('%Y-%m-%d %H:%M:%S'))
        ws.cell(row=row, column=2, value=log.operator_name)
        ws.cell(row=row, column=3, value=log.get_action_display())
        ws.cell(row=row, column=4, value=log.target_name or '')
        ws.cell(row=row, column=5, value=log.before_value or '')
        ws.cell(row=row, column=6, value=log.after_value or '')
        ws.cell(row=row, column=7, value=log.reason or '')
        ws.cell(row=row, column=8, value=log.ip_address or '')

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'操作审计日志_{datetime.now().strftime("%Y%m%d_%H%M%S")}.xlsx'
    )
