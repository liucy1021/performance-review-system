#!/usr/bin/env python3
"""
从Excel导入评价关系数据
"""
import os
import sys
from openpyxl import load_workbook
from werkzeug.security import generate_password_hash
from collections import defaultdict

# 设置应用上下文
from app import create_app, db
from app.models import User, Submission, Reviewer

def import_from_excel(file_path, sheet_name='2025.12-评价关系-总'):
    """从Excel导入数据"""
    print(f"正在读取文件: {file_path}")
    print(f"Sheet: {sheet_name}")

    wb = load_workbook(file_path, data_only=True)  # data_only=True 读取计算后的值
    ws = wb[sheet_name]

    print(f"总行数: {ws.max_row}, 总列数: {ws.max_column}")

    # 解析数据
    # 表头在第2-3行
    # 数据从第4行开始
    # 列结构:
    # A: 绩效排名方式
    # B: 评分人姓名
    # C: 评分人LDAP
    # D: 二级部门
    # E: 三级部门
    # F: 四级部门
    # G: 五级部门
    # H: 在职状态
    # I: 被评分同级LDAP
    # J: 被评分同级姓名
    # O: 被评分同级主管LDAP
    # P: 被评分同级主管姓名
    # U: 被评分下属LDAP
    # V: 被评分下属姓名
    # AA: 被评分上级LDAP
    # AB: 被评分上级姓名

    # 收集所有用户和评价关系
    users_data = {}  # ldap -> user_info
    relations = defaultdict(lambda: {
        'peer': [],           # 同级
        'peer_manager': [],   # 同级主管
        'subordinate': [],    # 下属
        'superior': []        # 上级
    })

    row_count = 0
    for row_idx, row in enumerate(ws.iter_rows(min_row=4, values_only=True), 4):
        # 跳过空行
        if not row[1] or not row[2]:  # 姓名和LDAP都为空
            continue

        name = str(row[1]).strip() if row[1] else ''
        ldap = str(row[2]).strip() if row[2] else ''

        if not ldap or not name:
            continue

        row_count += 1

        # 收集用户信息
        if ldap not in users_data:
            users_data[ldap] = {
                'name': name,
                'ldap': ldap,
                'dept_level2': str(row[3]).strip() if row[3] else '',
                'dept_level3': str(row[4]).strip() if row[4] else '',
                'dept_level4': str(row[5]).strip() if row[5] else '',
                'dept_level5': str(row[6]).strip() if row[6] else '',
                'status': str(row[7]).strip() if row[7] else '在职'
            }

        # 收集评价关系
        # 同级: I(8), J(9)
        peer_ldap = str(row[8]).strip() if row[8] else ''
        peer_name = str(row[9]).strip() if row[9] else ''
        if peer_ldap and peer_name and peer_ldap != ldap:
            rel = {'ldap': peer_ldap, 'name': peer_name}
            if rel not in relations[ldap]['peer']:
                relations[ldap]['peer'].append(rel)

        # 同级主管: O(14), P(15)
        pm_ldap = str(row[14]).strip() if row[14] else ''
        pm_name = str(row[15]).strip() if row[15] else ''
        if pm_ldap and pm_name:
            rel = {'ldap': pm_ldap, 'name': pm_name}
            if rel not in relations[ldap]['peer_manager']:
                relations[ldap]['peer_manager'].append(rel)

        # 下属: U(20), V(21)
        sub_ldap = str(row[20]).strip() if row[20] else ''
        sub_name = str(row[21]).strip() if row[21] else ''
        if sub_ldap and sub_name:
            rel = {'ldap': sub_ldap, 'name': sub_name}
            if rel not in relations[ldap]['subordinate']:
                relations[ldap]['subordinate'].append(rel)

        # 上级: AA(26), AB(27)
        sup_ldap = str(row[26]).strip() if row[26] else ''
        sup_name = str(row[27]).strip() if row[27] else ''
        if sup_ldap and sup_name:
            rel = {'ldap': sup_ldap, 'name': sup_name}
            if rel not in relations[ldap]['superior']:
                relations[ldap]['superior'].append(rel)

    print(f"读取数据行数: {row_count}")
    print(f"识别用户数: {len(users_data)}")

    return users_data, relations


def save_to_database(users_data, relations, admin_ldap='admin'):
    """保存到数据库"""
    app = create_app()

    with app.app_context():
        # 删除旧数据
        print("清理旧数据...")
        Reviewer.query.delete()
        Submission.query.delete()
        User.query.delete()
        db.session.commit()

        # 创建管理员账号
        admin = User(
            ldap_account=admin_ldap,
            name='管理员',
            dept_level2='管理部门',
            role='admin',
            password=generate_password_hash('admin123')
        )
        db.session.add(admin)

        # 创建HR账号
        hr = User(
            ldap_account='hr001',
            name='HR管理员',
            dept_level2='人力资源部',
            role='hr',
            password=generate_password_hash('123456')
        )
        db.session.add(hr)

        # 创建上级审核账号
        manager = User(
            ldap_account='manager001',
            name='审核经理',
            dept_level2='管理部门',
            role='manager',
            password=generate_password_hash('123456')
        )
        db.session.add(manager)

        # 创建员工账号
        print("创建用户账号...")
        user_map = {}  # ldap -> User
        for ldap, info in users_data.items():
            user = User(
                ldap_account=ldap,
                name=info['name'],
                dept_level2=info['dept_level2'],
                dept_level3=info['dept_level3'],
                dept_level4=info['dept_level4'],
                dept_level5=info['dept_level5'],
                status=info['status'],
                role='employee',
                password=generate_password_hash('123456')  # 默认密码
            )
            db.session.add(user)
            user_map[ldap] = user

        db.session.flush()  # 获取用户ID
        print(f"创建用户: {len(user_map)} 个")

        # 创建评价关系提交
        print("创建评价关系...")
        submission_count = 0
        reviewer_count = 0

        for ldap, user in user_map.items():
            rel = relations.get(ldap, {})

            # 检查是否有评价关系
            has_relations = any([
                rel.get('peer', []),
                rel.get('peer_manager', []),
                rel.get('subordinate', []),
                rel.get('superior', [])
            ])

            if not has_relations:
                continue

            # 创建提交记录
            submission = Submission(
                user_id=user.id,
                status='draft'  # 默认待修改状态
            )
            db.session.add(submission)
            db.session.flush()
            submission_count += 1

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
                    reviewer_count += 1

        db.session.commit()
        print(f"创建提交记录: {submission_count} 条")
        print(f"创建评分人记录: {reviewer_count} 条")
        print("导入完成!")

        # 显示统计
        print("\n=== 导入统计 ===")
        print(f"用户总数: {User.query.count()}")
        print(f"提交记录: {Submission.query.count()}")
        print(f"评分人记录: {Reviewer.query.count()}")
        print("\n登录账号:")
        print(f"  管理员: {admin_ldap} / admin123 (全盘查看)")
        print(f"  HR: hr001 / 123456")
        print(f"  上级: manager001 / 123456")
        print(f"  员工: 使用LDAP账号 / 123456")


if __name__ == '__main__':
    file_path = '/Users/liuchen12yicloud.com/Downloads/25年12月-360环评评价关系收集.xlsx'

    if len(sys.argv) > 1:
        file_path = sys.argv[1]

    if not os.path.exists(file_path):
        print(f"文件不存在: {file_path}")
        sys.exit(1)

    users_data, relations = import_from_excel(file_path)
    save_to_database(users_data, relations)
