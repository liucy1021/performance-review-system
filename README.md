# 绩效考评前期信息收集系统

用于收集员工的上级评分人和同级评分人信息，支持上级和HR审核流程。

## 快速启动

### 1. 安装依赖

```bash
cd performance-review-system
pip install -r requirements.txt
```

### 2. 启动服务

```bash
python run.py
```

### 3. 访问系统

- 本机访问: http://127.0.0.1:5000
- 局域网访问: http://<本机IP>:5000

### 演示账号

| 角色 | LDAP账号 | 密码 |
|------|----------|------|
| HR | hr001 | 123456 |
| 上级 | manager001 | 123456 |
| 员工 | emp001, emp002, emp003 | 123456 |

## 功能说明

### 员工
- 填写上级评分人和同级评分人信息
- 提交后等待审核
- 被驳回后可修改重新提交

### 上级
- 审核下属提交的评分人信息
- 可增加、删除、修改评分人
- 通过或驳回

### HR
- 最终审核所有提交
- 可调整评分人名单
- 导出已完成的数据为Excel

## 技术栈

- 后端: Python Flask
- 数据库: SQLite
- 前端: Bootstrap 5
- 导出: openpyxl

## 目录结构

```
performance-review-system/
├── app/
│   ├── __init__.py      # 应用初始化
│   ├── models.py        # 数据模型
│   ├── routes/          # 路由
│   │   ├── auth.py      # 登录认证
│   │   ├── employee.py  # 员工功能
│   │   ├── manager.py   # 上级审核
│   │   └── hr.py        # HR功能
│   └── templates/       # 页面模板
├── data/                # 数据库文件
├── docs/                # 文档
├── config.py            # 配置
├── requirements.txt     # 依赖
├── run.py              # 启动入口
└── README.md
```
