"""
通知中心路由
"""
from flask import Blueprint, render_template, redirect, url_for, flash, request, jsonify
from flask_login import login_required, current_user
from app import db
from app.models import Notification
from app.utils import mark_notification_read, mark_all_notifications_read, get_unread_notification_count

bp = Blueprint('notifications', __name__, url_prefix='/notifications')


@bp.route('/')
@login_required
def notification_list():
    """通知列表"""
    page = request.args.get('page', 1, type=int)
    per_page = 20

    notifications = Notification.query.filter_by(
        user_id=current_user.id
    ).order_by(
        Notification.is_read,
        Notification.created_at.desc()
    ).paginate(page=page, per_page=per_page, error_out=False)

    return render_template('notifications/list.html', notifications=notifications)


@bp.route('/<int:notification_id>/read', methods=['POST'])
@login_required
def mark_read(notification_id):
    """标记单条通知为已读"""
    notification = mark_notification_read(notification_id, current_user.id)

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'success': True})

    if notification and notification.link:
        return redirect(notification.link)

    return redirect(url_for('notifications.notification_list'))


@bp.route('/read-all', methods=['POST'])
@login_required
def mark_all_read():
    """标记所有通知为已读"""
    mark_all_notifications_read(current_user.id)

    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return jsonify({'success': True})

    flash('所有通知已标记为已读', 'success')
    return redirect(url_for('notifications.notification_list'))


@bp.route('/unread-count')
@login_required
def unread_count():
    """获取未读通知数量 (AJAX)"""
    count = get_unread_notification_count(current_user.id)
    return jsonify({'count': count})


@bp.route('/<int:notification_id>/delete', methods=['POST'])
@login_required
def delete_notification(notification_id):
    """删除通知"""
    notification = Notification.query.filter_by(
        id=notification_id,
        user_id=current_user.id
    ).first()

    if notification:
        db.session.delete(notification)
        db.session.commit()
        flash('通知已删除', 'success')
    else:
        flash('通知不存在', 'error')

    return redirect(url_for('notifications.notification_list'))
