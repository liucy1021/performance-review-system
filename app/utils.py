"""
工具函数模块
"""
from flask import request
from flask_login import current_user
from app import db
from app.models import AuditLog, Notification, ReminderLog
from datetime import datetime


def log_audit(action_type, target_id=None, target_type=None, target_name=None,
              before_value=None, after_value=None, reason=None, operator=None):
    """
    记录操作审计日志

    Args:
        action_type: 操作类型 (见 AuditLog.ACTION_*)
        target_id: 操作对象ID
        target_type: 操作对象类型
        target_name: 操作对象名称
        before_value: 修改前值
        after_value: 修改后值
        reason: 操作原因
        operator: 操作人 (默认当前用户)
    """
    if operator is None:
        operator = current_user

    ip_address = request.remote_addr if request else None

    log = AuditLog(
        operator_id=operator.id,
        operator_name=operator.name,
        action_type=action_type,
        target_id=target_id,
        target_type=target_type,
        target_name=target_name,
        before_value=str(before_value) if before_value is not None else None,
        after_value=str(after_value) if after_value is not None else None,
        reason=reason,
        ip_address=ip_address
    )
    db.session.add(log)
    db.session.commit()
    return log


def send_notification(user_id, notification_type, title, content=None, link=None):
    """
    发送站内通知

    Args:
        user_id: 接收用户ID
        notification_type: 通知类型 (见 Notification.TYPE_*)
        title: 通知标题
        content: 通知内容
        link: 关联链接
    """
    notification = Notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        content=content,
        link=link
    )
    db.session.add(notification)
    db.session.commit()
    return notification


def send_notifications_batch(user_ids, notification_type, title, content=None, link=None):
    """
    批量发送站内通知

    Args:
        user_ids: 接收用户ID列表
        notification_type: 通知类型
        title: 通知标题
        content: 通知内容
        link: 关联链接
    """
    notifications = []
    for user_id in user_ids:
        notification = Notification(
            user_id=user_id,
            notification_type=notification_type,
            title=title,
            content=content,
            link=link
        )
        notifications.append(notification)
        db.session.add(notification)
    db.session.commit()
    return notifications


def log_reminder(cycle_id, trigger_type, target_users, reminder_type=None, operator_id=None):
    """
    记录催办日志

    Args:
        cycle_id: 考评周期ID
        trigger_type: 触发类型 (auto/manual)
        target_users: 催办对象列表 [{'id': 1, 'name': 'xxx'}, ...]
        reminder_type: 催办类型
        operator_id: 操作人ID (手动催办时)
    """
    log = ReminderLog(
        cycle_id=cycle_id,
        trigger_type=trigger_type,
        operator_id=operator_id,
        reminder_type=reminder_type
    )
    log.set_target_users(target_users)
    db.session.add(log)
    db.session.commit()
    return log


def get_unread_notification_count(user_id):
    """获取未读通知数量"""
    return Notification.query.filter_by(user_id=user_id, is_read=False).count()


def mark_notification_read(notification_id, user_id):
    """标记通知为已读"""
    notification = Notification.query.filter_by(id=notification_id, user_id=user_id).first()
    if notification:
        notification.is_read = True
        notification.read_at = datetime.utcnow()
        db.session.commit()
    return notification


def mark_all_notifications_read(user_id):
    """标记所有通知为已读"""
    Notification.query.filter_by(user_id=user_id, is_read=False).update({
        'is_read': True,
        'read_at': datetime.utcnow()
    })
    db.session.commit()


def validate_peer_count(submission, cycle):
    """
    验证评价关系中同级人数是否符合要求

    Returns:
        (is_valid, error_message)
    """
    peer_count = submission.reviewers.filter_by(reviewer_type='peer').count()
    min_count = cycle.min_peer_count if cycle else 3
    max_count = cycle.max_peer_count if cycle else 10

    if peer_count < min_count:
        return False, f'同级评价人数不能少于{min_count}人，当前{peer_count}人'
    if peer_count > max_count:
        return False, f'同级评价人数不能超过{max_count}人，当前{peer_count}人'

    return True, None


def validate_superior_required(submission):
    """
    验证是否填写了上级

    Returns:
        (is_valid, error_message)
    """
    superior_count = submission.reviewers.filter_by(reviewer_type='superior').count()
    if superior_count < 1:
        return False, '必须至少填写1位上级'
    return True, None


def check_mutual_evaluation(submission, all_submissions=None):
    """
    检查是否存在互评关系

    Returns:
        list of mutual reviewers with their names
    """
    mutual_list = []
    user_id = submission.user_id

    # 获取当前用户填写的评价人
    reviewers = submission.reviewers.all()
    reviewer_ldaps = {r.reviewer_ldap for r in reviewers if r.reviewer_ldap}

    from app.models import User, Submission, Reviewer

    # 检查这些评价人是否也把当前用户列为评价人
    for ldap in reviewer_ldaps:
        reviewer_user = User.query.filter_by(ldap_account=ldap).first()
        if reviewer_user:
            # 查找该用户的评价关系提交
            their_submission = Submission.query.filter_by(user_id=reviewer_user.id).first()
            if their_submission:
                # 查找是否包含当前用户
                from app.models import User as UserModel
                current_user_obj = UserModel.query.get(user_id)
                if current_user_obj:
                    mutual_reviewer = their_submission.reviewers.filter_by(
                        reviewer_ldap=current_user_obj.ldap_account
                    ).first()
                    if mutual_reviewer:
                        mutual_list.append({
                            'name': reviewer_user.name,
                            'ldap': ldap
                        })

    return mutual_list
