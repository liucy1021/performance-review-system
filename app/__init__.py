from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from config import Config
import os

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = 'auth.login'
login_manager.login_message = '请先登录'

def create_app(config_class=Config):
    app = Flask(__name__)
    app.config.from_object(config_class)

    # 确保数据目录存在
    data_dir = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'data')
    os.makedirs(data_dir, exist_ok=True)

    db.init_app(app)
    login_manager.init_app(app)

    from app.routes import auth, employee, manager, hr, evaluation, notifications
    app.register_blueprint(auth.bp)
    app.register_blueprint(employee.bp)
    app.register_blueprint(manager.bp)
    app.register_blueprint(hr.bp)
    app.register_blueprint(evaluation.bp)
    app.register_blueprint(notifications.bp)

    # 注入通知数量到所有模板
    @app.context_processor
    def inject_notification_count():
        from flask_login import current_user
        if current_user.is_authenticated:
            from app.utils import get_unread_notification_count
            return {'unread_notification_count': get_unread_notification_count(current_user.id)}
        return {'unread_notification_count': 0}

    # 主页重定向
    @app.route('/')
    def index():
        from flask import redirect, url_for
        from flask_login import current_user
        if current_user.is_authenticated:
            if current_user.role == 'hr':
                return redirect(url_for('hr.dashboard'))
            elif current_user.role == 'manager':
                return redirect(url_for('manager.dashboard'))
            else:
                return redirect(url_for('employee.dashboard'))
        return redirect(url_for('auth.login'))

    # 错误页面处理
    @app.errorhandler(404)
    def not_found_error(error):
        from flask import render_template
        return render_template('errors/error.html',
                               error_code=404,
                               title='页面未找到',
                               message='您访问的页面不存在或已被移除'), 404

    @app.errorhandler(403)
    def forbidden_error(error):
        from flask import render_template
        return render_template('errors/error.html',
                               error_code=403,
                               title='无权访问',
                               message='您没有权限访问此页面'), 403

    @app.errorhandler(500)
    def internal_error(error):
        from flask import render_template
        db.session.rollback()
        return render_template('errors/error.html',
                               error_code=500,
                               title='服务器错误',
                               message='服务器暂时出现问题，请稍后再试'), 500

    @app.errorhandler(Exception)
    def handle_exception(error):
        from flask import render_template
        import traceback
        app.logger.error(f'Unhandled exception: {str(error)}\n{traceback.format_exc()}')
        db.session.rollback()
        return render_template('errors/error.html',
                               error_code=500,
                               title='出错了',
                               message='系统暂时无法处理您的请求，请稍后再试'), 500

    with app.app_context():
        db.create_all()
        init_demo_data()

    return app

def init_demo_data():
    """初始化演示数据 - 仅在数据库为空时创建管理账号"""
    from app.models import User
    from werkzeug.security import generate_password_hash

    # 检查是否已有数据
    if User.query.first() is not None:
        return

    # 仅创建管理员账号，员工数据由导入脚本处理
    admin = User(
        ldap_account='admin',
        name='管理员',
        dept_level2='管理部门',
        role='admin',
        password=generate_password_hash('admin123')
    )
    db.session.add(admin)
    db.session.commit()
    print('管理员账号初始化完成: admin / admin123')
