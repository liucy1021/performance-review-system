from app import db, login_manager
from flask_login import UserMixin
from datetime import datetime

@login_manager.user_loader
def load_user(id):
    return User.query.get(int(id))

class User(UserMixin, db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    ldap_account = db.Column(db.String(64), unique=True, nullable=False, index=True)
    name = db.Column(db.String(64), nullable=False)
    # 部门信息（二级到五级）
    dept_level2 = db.Column(db.String(64), default='')
    dept_level3 = db.Column(db.String(64), default='')
    dept_level4 = db.Column(db.String(64), default='')
    dept_level5 = db.Column(db.String(64), default='')

    role = db.Column(db.String(20), default='employee')  # employee, manager, hr, admin
    password = db.Column(db.String(256), nullable=False)
    status = db.Column(db.String(20), default='在职')  # 在职状态
    account_status = db.Column(db.String(20), default='approved')  # pending, approved, rejected
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def is_account_approved(self):
        """账号是否已审核通过"""
        return self.account_status == 'approved'

    def get_account_status_display(self):
        status_map = {
            'pending': '待审核',
            'approved': '已通过',
            'rejected': '已拒绝'
        }
        return status_map.get(self.account_status, self.account_status)

    # 关系
    submissions = db.relationship('Submission', backref='user', lazy='dynamic',
                                   foreign_keys='Submission.user_id')

    def get_full_dept(self):
        """获取完整部门路径"""
        parts = [self.dept_level2, self.dept_level3, self.dept_level4, self.dept_level5]
        return '-'.join([p for p in parts if p])

    @property
    def is_calibrator(self):
        """是否是校准负责人（被HR指定负责某个部门的校准）"""
        if self.role in ['hr', 'admin']:
            return True
        # 检查是否被指定为任何校准会议的负责人
        from app.models import CalibrationSession
        return CalibrationSession.query.filter_by(
            calibrator_id=self.id
        ).filter(CalibrationSession.status != 'confirmed').first() is not None

    def __repr__(self):
        return f'<User {self.ldap_account}>'


class Submission(db.Model):
    __tablename__ = 'submissions'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    status = db.Column(db.String(20), default='draft')
    # draft: 草稿/待修改
    # pending_manager: 待上级审核
    # pending_hr: 待HR审核
    # approved: 已通过
    # rejected_by_manager: 被上级驳回
    # rejected_by_hr: 被HR驳回

    reject_reason = db.Column(db.Text, nullable=True)
    rejected_by = db.Column(db.String(20), nullable=True)

    submitted_at = db.Column(db.DateTime, nullable=True)
    manager_reviewed_at = db.Column(db.DateTime, nullable=True)
    manager_reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    hr_reviewed_at = db.Column(db.DateTime, nullable=True)
    hr_reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    reviewers = db.relationship('Reviewer', backref='submission', lazy='dynamic',
                                cascade='all, delete-orphan')
    manager_reviewer = db.relationship('User', foreign_keys=[manager_reviewed_by])
    hr_reviewer = db.relationship('User', foreign_keys=[hr_reviewed_by])

    def get_status_display(self):
        status_map = {
            'draft': '待修改',
            'pending_manager': '待上级审核',
            'pending_hr': '待HR审核',
            'approved': '已通过',
            'rejected_by_manager': '被上级驳回',
            'rejected_by_hr': '被HR驳回'
        }
        return status_map.get(self.status, self.status)

    def get_reviewers_by_type(self, reviewer_type):
        return self.reviewers.filter_by(reviewer_type=reviewer_type).all()

    def get_peer_reviewers(self):
        """同级评分人"""
        return self.get_reviewers_by_type('peer')

    def get_peer_manager_reviewers(self):
        """同级主管评分人"""
        return self.get_reviewers_by_type('peer_manager')

    def get_subordinate_reviewers(self):
        """下属评分人"""
        return self.get_reviewers_by_type('subordinate')

    def get_superior_reviewers(self):
        """上级评分人"""
        return self.get_reviewers_by_type('superior')

    def __repr__(self):
        return f'<Submission {self.id} by User {self.user_id}>'


class Reviewer(db.Model):
    __tablename__ = 'reviewers'

    id = db.Column(db.Integer, primary_key=True)
    submission_id = db.Column(db.Integer, db.ForeignKey('submissions.id'), nullable=False)
    # 评分人类型：peer(同级), peer_manager(同级主管), subordinate(下属), superior(上级)
    reviewer_type = db.Column(db.String(20), nullable=False)
    reviewer_name = db.Column(db.String(64), nullable=False)
    reviewer_ldap = db.Column(db.String(64), nullable=True)
    added_by = db.Column(db.String(20), default='import')  # import, employee, manager, hr
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def get_type_display(self):
        type_map = {
            'peer': '需打分同级',
            'peer_manager': '需打分同级主管',
            'subordinate': '需打分下属',
            'superior': '需打分上级'
        }
        return type_map.get(self.reviewer_type, self.reviewer_type)

    def __repr__(self):
        return f'<Reviewer {self.reviewer_name} ({self.reviewer_type})>'


class DeptManager(db.Model):
    """部门审核人配置 - 指定哪些用户负责审核哪些部门"""
    __tablename__ = 'dept_managers'

    id = db.Column(db.Integer, primary_key=True)
    manager_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 部门层级：2=二级部门, 3=三级部门, 4=四级部门, 5=五级部门
    dept_level = db.Column(db.Integer, nullable=False, default=2)
    # 部门名称
    dept_name = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # 关系
    manager = db.relationship('User', backref='managed_depts')

    def get_level_display(self):
        level_map = {2: '二级部门', 3: '三级部门', 4: '四级部门', 5: '五级部门'}
        return level_map.get(self.dept_level, f'{self.dept_level}级部门')

    def __repr__(self):
        return f'<DeptManager {self.manager_id} -> {self.dept_name}>'


# ==================== 绩效考评模块 ====================

class EvalCycle(db.Model):
    """考评周期"""
    __tablename__ = 'eval_cycles'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)  # 如：2024年上半年绩效考评
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    # draft: 草稿, collecting: 收集评价关系中, scoring: 打分中, reviewing: 审核中,
    # calibrating: 校准中, completed: 已完成, paused: 已暂停
    status = db.Column(db.String(20), default='draft')
    previous_status = db.Column(db.String(20), nullable=True)  # 暂停前的状态
    # 是否需要重新确认评价关系
    require_relation_review = db.Column(db.Boolean, default=False)

    # 催办提醒配置 (JSON格式)
    reminder_config_json = db.Column(db.Text, nullable=True)
    # 结果是否已下发
    result_published = db.Column(db.Boolean, default=False)
    result_published_at = db.Column(db.DateTime, nullable=True)
    result_published_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # 评价关系校验配置
    min_peer_count = db.Column(db.Integer, default=3)  # 同级最少人数
    max_peer_count = db.Column(db.Integer, default=10)  # 同级最多人数

    # 权重配置 - 普通员工（无下属）
    weight_skill_test = db.Column(db.Float, default=0.3)  # 功底测 30%
    weight_superior = db.Column(db.Float, default=0.5)    # 上级 50%
    weight_peer = db.Column(db.Float, default=0.2)        # 同级 20%

    # 权重配置 - 有下属的员工（管理者）
    weight_mgr_skill_test = db.Column(db.Float, default=0.3)   # 功底测 30%
    weight_mgr_superior = db.Column(db.Float, default=0.5)     # 上级 50%
    weight_mgr_peer = db.Column(db.Float, default=0.05)        # 同级/同级主管 5%
    weight_mgr_subordinate = db.Column(db.Float, default=0.15) # 下级 15% (调整为15%使总和100%)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # 关系
    dimensions = db.relationship('EvalDimension', backref='cycle', lazy='dynamic',
                                  cascade='all, delete-orphan')
    tasks = db.relationship('EvalTask', backref='cycle', lazy='dynamic',
                            cascade='all, delete-orphan')

    def get_status_display(self):
        status_map = {
            'draft': '草稿',
            'collecting': '收集评价关系中',
            'scoring': '打分进行中',
            'reviewing': '审核中',
            'calibrating': '校准中',
            'completed': '已完成',
            'paused': '已暂停'
        }
        return status_map.get(self.status, self.status)

    def __repr__(self):
        return f'<EvalCycle {self.name}>'


class EvalDimension(db.Model):
    """考评维度"""
    __tablename__ = 'eval_dimensions'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    # 适用的关系类型：peer, peer_manager, subordinate, superior, all
    relation_type = db.Column(db.String(20), nullable=False, default='all')
    name = db.Column(db.String(100), nullable=False)  # 维度名称
    description = db.Column(db.Text, nullable=True)  # 维度说明
    weight = db.Column(db.Float, default=1.0)  # 权重
    sort_order = db.Column(db.Integer, default=0)  # 排序
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def get_relation_type_display(self):
        type_map = {
            'all': '全部',
            'peer': '同级',
            'peer_manager': '同级主管',
            'subordinate': '下属',
            'superior': '上级'
        }
        return type_map.get(self.relation_type, self.relation_type)

    def __repr__(self):
        return f'<EvalDimension {self.name}>'


class EvalTask(db.Model):
    """考评任务 - 谁给谁打分"""
    __tablename__ = 'eval_tasks'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    # 评分人（当前用户要给谁打分）
    evaluator_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 被评人
    evaluatee_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 关系类型
    relation_type = db.Column(db.String(20), nullable=False)
    # draft: 待打分, submitted: 已提交待审核, approved: 已通过,
    # calibrating: 校准中, calibrated: 已校准, completed: 已完成
    status = db.Column(db.String(20), default='draft')

    submitted_at = db.Column(db.DateTime, nullable=True)
    reviewed_at = db.Column(db.DateTime, nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    evaluator = db.relationship('User', foreign_keys=[evaluator_id], backref='eval_tasks_as_evaluator')
    evaluatee = db.relationship('User', foreign_keys=[evaluatee_id], backref='eval_tasks_as_evaluatee')
    reviewer = db.relationship('User', foreign_keys=[reviewed_by])
    scores = db.relationship('EvalScore', backref='task', lazy='dynamic', cascade='all, delete-orphan')

    def get_status_display(self):
        status_map = {
            'draft': '待打分',
            'submitted': '待审核',
            'approved': '已通过',
            'calibrating': '校准中',
            'calibrated': '已校准',
            'completed': '已完成'
        }
        return status_map.get(self.status, self.status)

    def get_relation_type_display(self):
        type_map = {
            'peer': '同级',
            'peer_manager': '同级主管',
            'subordinate': '下属',
            'superior': '上级'
        }
        return type_map.get(self.relation_type, self.relation_type)

    def get_total_score(self):
        """计算总分（加权平均）"""
        scores = self.scores.all()
        if not scores:
            return None
        total_weight = sum(s.dimension.weight for s in scores if s.score is not None)
        if total_weight == 0:
            return None
        weighted_sum = sum(s.score * s.dimension.weight for s in scores if s.score is not None)
        return round(weighted_sum / total_weight, 2)

    def get_calibrated_total_score(self):
        """计算校准后总分"""
        scores = self.scores.all()
        if not scores:
            return None
        total_weight = sum(s.dimension.weight for s in scores if s.score is not None)
        if total_weight == 0:
            return None
        weighted_sum = sum((s.calibrated_score or s.score) * s.dimension.weight
                          for s in scores if s.score is not None)
        return round(weighted_sum / total_weight, 2)

    def __repr__(self):
        return f'<EvalTask {self.evaluator_id} -> {self.evaluatee_id}>'


class EvalScore(db.Model):
    """考评分数"""
    __tablename__ = 'eval_scores'

    id = db.Column(db.Integer, primary_key=True)
    task_id = db.Column(db.Integer, db.ForeignKey('eval_tasks.id'), nullable=False)
    dimension_id = db.Column(db.Integer, db.ForeignKey('eval_dimensions.id'), nullable=False)
    score = db.Column(db.Integer, nullable=True)  # 1-5分
    comment = db.Column(db.Text, nullable=True)  # 评语（非必填）

    # 校准相关
    calibrated_score = db.Column(db.Integer, nullable=True)  # 校准后分数
    calibrated_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    calibrated_at = db.Column(db.DateTime, nullable=True)
    calibration_reason = db.Column(db.Text, nullable=True)  # 校准原因

    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    dimension = db.relationship('EvalDimension')
    calibrator = db.relationship('User', foreign_keys=[calibrated_by])

    def get_final_score(self):
        """获取最终分数（优先使用校准分数）"""
        return self.calibrated_score if self.calibrated_score is not None else self.score

    def __repr__(self):
        return f'<EvalScore Task{self.task_id} Dim{self.dimension_id}: {self.score}>'


class SkillTestScore(db.Model):
    """功底测成绩"""
    __tablename__ = 'skill_test_scores'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 功底测成绩（可以存多次考试的均分或单次成绩）
    score = db.Column(db.Float, nullable=True)
    # 原始分数详情（如有多次考试）
    score_detail = db.Column(db.String(200), nullable=True)  # 如 "第一次:85, 第二次:90"
    notes = db.Column(db.Text, nullable=True)
    imported_at = db.Column(db.DateTime, default=datetime.utcnow)
    imported_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # 关系 - 不使用backref避免冲突
    cycle = db.relationship('EvalCycle')
    user = db.relationship('User', foreign_keys=[user_id])
    importer = db.relationship('User', foreign_keys=[imported_by])

    def __repr__(self):
        return f'<SkillTestScore User{self.user_id}: {self.score}>'


class DimensionTemplate(db.Model):
    """评分维度模板"""
    __tablename__ = 'dimension_templates'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)  # 模板名称
    description = db.Column(db.Text, nullable=True)
    # 存储维度配置的JSON
    dimensions_json = db.Column(db.Text, nullable=False)
    is_default = db.Column(db.Boolean, default=False)  # 是否为默认模板
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    creator = db.relationship('User', foreign_keys=[created_by])

    def get_dimensions(self):
        """获取维度列表"""
        import json
        return json.loads(self.dimensions_json) if self.dimensions_json else []

    def set_dimensions(self, dimensions):
        """设置维度列表"""
        import json
        self.dimensions_json = json.dumps(dimensions, ensure_ascii=False)

    def __repr__(self):
        return f'<DimensionTemplate {self.name}>'


class CalibrationSession(db.Model):
    """校准会议记录"""
    __tablename__ = 'calibration_sessions'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    # 校准的部门（使用二级部门）
    dept_name = db.Column(db.String(64), nullable=False)
    # pending: 待校准, in_progress: 进行中, submitted: 已提交待HR确认, confirmed: 已确认
    status = db.Column(db.String(20), default='pending')

    # HR指定的校准负责人
    calibrator_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    started_at = db.Column(db.DateTime, nullable=True)
    started_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    submitted_at = db.Column(db.DateTime, nullable=True)
    confirmed_at = db.Column(db.DateTime, nullable=True)
    confirmed_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    notes = db.Column(db.Text, nullable=True)  # 校准说明
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # 关系
    cycle = db.relationship('EvalCycle', backref='calibration_sessions')
    calibrator = db.relationship('User', foreign_keys=[calibrator_id])
    starter = db.relationship('User', foreign_keys=[started_by])
    confirmer = db.relationship('User', foreign_keys=[confirmed_by])

    def get_status_display(self):
        status_map = {
            'pending': '待校准',
            'in_progress': '进行中',
            'submitted': '待HR确认',
            'confirmed': '已确认'
        }
        return status_map.get(self.status, self.status)

    def __repr__(self):
        return f'<CalibrationSession {self.dept_name}>'


class EvalResult(db.Model):
    """绩效结果"""
    __tablename__ = 'eval_results'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 最终等级 (A/B/C 或 优秀/良好/待改进)
    final_grade = db.Column(db.String(20), nullable=True)
    # 综合分数
    final_score = db.Column(db.Float, nullable=True)
    # 是否对员工可见
    is_published = db.Column(db.Boolean, default=False)
    published_at = db.Column(db.DateTime, nullable=True)
    published_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    # 备注
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # 关系
    cycle = db.relationship('EvalCycle', backref='results')
    user = db.relationship('User', foreign_keys=[user_id], backref='eval_results')
    publisher = db.relationship('User', foreign_keys=[published_by])

    def get_grade_display(self):
        """获取等级显示"""
        grade_map = {
            'A': '优秀',
            'B': '良好',
            'C': '合格',
            'D': '待改进',
            'E': '不合格'
        }
        return grade_map.get(self.final_grade, self.final_grade or '未评定')

    def __repr__(self):
        return f'<EvalResult User{self.user_id}: {self.final_grade}>'


class Appeal(db.Model):
    """结果申诉"""
    __tablename__ = 'appeals'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 申诉内容
    content = db.Column(db.Text, nullable=False)
    # 状态: pending(待处理), processing(处理中), resolved(已解决), rejected(不予受理)
    status = db.Column(db.String(20), default='pending')
    # HR处理备注
    hr_note = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    handled_at = db.Column(db.DateTime, nullable=True)
    handled_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)

    # 关系
    cycle = db.relationship('EvalCycle', backref='appeals')
    user = db.relationship('User', foreign_keys=[user_id], backref='appeals')
    handler = db.relationship('User', foreign_keys=[handled_by])

    def get_status_display(self):
        status_map = {
            'pending': '待处理',
            'processing': '处理中',
            'resolved': '已解决',
            'rejected': '不予受理'
        }
        return status_map.get(self.status, self.status)

    def __repr__(self):
        return f'<Appeal {self.id} by User{self.user_id}>'


class AuditLog(db.Model):
    """操作审计日志"""
    __tablename__ = 'audit_logs'

    id = db.Column(db.Integer, primary_key=True)
    operator_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    operator_name = db.Column(db.String(64), nullable=False)
    # 操作类型
    action_type = db.Column(db.String(50), nullable=False)
    # 操作对象
    target_id = db.Column(db.Integer, nullable=True)
    target_type = db.Column(db.String(50), nullable=True)
    target_name = db.Column(db.String(100), nullable=True)  # 便于显示
    # 修改前后值
    before_value = db.Column(db.Text, nullable=True)
    after_value = db.Column(db.Text, nullable=True)
    # 操作原因/说明
    reason = db.Column(db.Text, nullable=True)
    # IP地址
    ip_address = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # 关系
    operator = db.relationship('User', foreign_keys=[operator_id])

    # 操作类型常量
    ACTION_SCORE_MODIFY = 'score_modify'  # HR修改打分
    ACTION_CALIBRATION = 'calibration'  # 校准调整
    ACTION_SKILL_IMPORT = 'skill_import'  # 功底测导入
    ACTION_SKILL_MODIFY = 'skill_modify'  # 功底测修改
    ACTION_RELATION_REJECT = 'relation_reject'  # 评价关系驳回
    ACTION_REMINDER_SEND = 'reminder_send'  # 发送催办
    ACTION_RESULT_PUBLISH = 'result_publish'  # 结果下发
    ACTION_RESIGNATION_HANDLE = 'resignation_handle'  # 离职处理
    ACTION_APPEAL_HANDLE = 'appeal_handle'  # 申诉处理

    def get_action_display(self):
        action_map = {
            'score_modify': 'HR修改打分',
            'calibration': '校准调整分数',
            'skill_import': '功底测成绩导入',
            'skill_modify': '功底测成绩修改',
            'relation_reject': '评价关系驳回',
            'reminder_send': '发送催办提醒',
            'result_publish': '绩效结果下发',
            'resignation_handle': '离职人员处理',
            'appeal_handle': '申诉处理'
        }
        return action_map.get(self.action_type, self.action_type)

    def __repr__(self):
        return f'<AuditLog {self.action_type} by {self.operator_name}>'


class ReminderLog(db.Model):
    """催办记录"""
    __tablename__ = 'reminder_logs'

    id = db.Column(db.Integer, primary_key=True)
    cycle_id = db.Column(db.Integer, db.ForeignKey('eval_cycles.id'), nullable=False)
    # 触发类型: auto(自动), manual(手动)
    trigger_type = db.Column(db.String(20), nullable=False, default='manual')
    # 手动催办时的操作人
    operator_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    # 催办对象 (JSON列表)
    target_users_json = db.Column(db.Text, nullable=True)
    # 催办类型说明
    reminder_type = db.Column(db.String(50), nullable=True)  # scoring_reminder, relation_reminder等
    sent_at = db.Column(db.DateTime, default=datetime.utcnow)

    # 关系
    cycle = db.relationship('EvalCycle', backref='reminder_logs')
    operator = db.relationship('User', foreign_keys=[operator_id])

    def get_target_users(self):
        """获取催办对象列表"""
        import json
        return json.loads(self.target_users_json) if self.target_users_json else []

    def set_target_users(self, users):
        """设置催办对象列表"""
        import json
        self.target_users_json = json.dumps(users, ensure_ascii=False)

    def get_trigger_display(self):
        return '自动' if self.trigger_type == 'auto' else '手动'

    def __repr__(self):
        return f'<ReminderLog {self.trigger_type} at {self.sent_at}>'


class Notification(db.Model):
    """站内通知"""
    __tablename__ = 'notifications'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    # 通知类型
    notification_type = db.Column(db.String(50), nullable=False)
    # 标题
    title = db.Column(db.String(200), nullable=False)
    # 内容
    content = db.Column(db.Text, nullable=True)
    # 关联链接
    link = db.Column(db.String(500), nullable=True)
    # 是否已读
    is_read = db.Column(db.Boolean, default=False)
    read_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # 关系
    user = db.relationship('User', backref='notifications')

    # 通知类型常量
    TYPE_SCORING_REMINDER = 'scoring_reminder'  # 打分提醒
    TYPE_RELATION_REJECTED = 'relation_rejected'  # 评价关系被驳回
    TYPE_RELATION_APPROVED = 'relation_approved'  # 评价关系已通过
    TYPE_RESULT_PUBLISHED = 'result_published'  # 绩效结果已下发
    TYPE_APPEAL_RESULT = 'appeal_result'  # 申诉处理结果
    TYPE_SYSTEM = 'system'  # 系统通知

    def get_type_display(self):
        type_map = {
            'scoring_reminder': '打分提醒',
            'relation_rejected': '关系驳回',
            'relation_approved': '关系通过',
            'result_published': '结果下发',
            'appeal_result': '申诉结果',
            'system': '系统通知'
        }
        return type_map.get(self.notification_type, self.notification_type)

    def __repr__(self):
        return f'<Notification {self.title} to User{self.user_id}>'
