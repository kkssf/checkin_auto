import sys
import os
import pathlib
import shutil

# 确保项目根目录在 sys.path 中，以便正确导入 checkin 包
if getattr(sys, 'frozen', False):
    script_dir = os.path.dirname(sys.executable)
    # 切换工作目录到 exe 所在目录，解决快捷方式启动路径问题
    os.chdir(script_dir)
else:
    script_dir = os.path.abspath(os.path.dirname(__file__))

sys.path.insert(0, script_dir)

def ensure_config():
    """检查并初始化配置文件"""
    # 获取程序运行的实际目录（如果是打包后的 exe，则为 exe 所在目录）
    if getattr(sys, 'frozen', False):
        base_dir = pathlib.Path(sys.executable).parent
        # 打包后的内置资源目录
        bundle_dir = pathlib.Path(sys._MEIPASS)
    else:
        base_dir = pathlib.Path(script_dir)
        bundle_dir = base_dir

    config_dir = base_dir / "config"
    config_file = config_dir / "config.yaml"
    
    # 模板文件位置：如果是打包环境，从 bundle_dir 读取；否则从当前目录读取
    example_file = bundle_dir / "config" / "config.example.yaml"
    
    if not config_file.exists():
        config_dir.mkdir(parents=True, exist_ok=True)
        if example_file.exists():
            try:
                shutil.copy2(example_file, config_file)
                print(f"Created config.yaml from example at {config_file}")
            except Exception as e:
                print(f"Failed to create config.yaml: {e}")
        else:
            print(f"Example config not found at {example_file}")

from checkin.gui import main

if __name__ == "__main__":
    ensure_config()
    main()
