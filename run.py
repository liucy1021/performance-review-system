#!/usr/bin/env python3
"""
绩效考评前期信息收集系统 - 启动入口
"""
from app import create_app

app = create_app()

if __name__ == '__main__':
    print('=' * 50)
    print('绩效考评前期信息收集系统')
    print('=' * 50)
    print('访问地址: http://127.0.0.1:5000')
    print('局域网访问: http://<本机IP>:5000')
    print('')
    print('演示账号:')
    print('  HR:   hr001 / 123456')
    print('  上级: manager001 / 123456')
    print('  员工: emp001, emp002, emp003 / 123456')
    print('=' * 50)

    # host='0.0.0.0' 允许局域网内其他设备访问
    app.run(host='0.0.0.0', port=8080, debug=True)
