import time
import subprocess
import os
import sys

def is_process_running(process_name):
    """检查进程是否正在运行 (Windows 专用)"""
    try:
        # 使用 tasklist 命令检查，避免依赖 psutil
        output = subprocess.check_output(
            ['tasklist', '/FI', f'IMAGENAME eq {process_name}'], 
            creationflags=0x08000000, 
            text=True
        )
        return process_name.lower() in output.lower()
    except Exception:
        return False

def main():
    # 要监控的可执行文件名
    target_exe = "CheckInAuto.exe"
    watchdog_exe = "Watchdog_CheckInAuto.exe"
    
    # 确定目标路径
    if getattr(sys, 'frozen', False):
        base_dir = os.path.dirname(sys.executable)
        # 切换工作目录到 exe 所在目录
        os.chdir(base_dir)
    else:
        base_dir = os.path.dirname(os.path.abspath(__file__))
        # 如果在开发环境下，尝试去 dist 找
        dist_dir = os.path.join(base_dir, "dist")
        if os.path.exists(os.path.join(dist_dir, target_exe)):
            base_dir = dist_dir

    target_path = os.path.join(base_dir, target_exe)
    stop_file = os.path.join(base_dir, "stop_watchdog.txt")
    log_path = os.path.join(base_dir, "watchdog.log")
    
    def log(msg):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {msg}\n")
        except Exception:
            pass

    log(f"守护进程已启动。监控目标: {target_path}")

    while True:
        # 检查是否存在停止信号文件
        if os.path.exists(stop_file):
            log("检测到停止信号文件，守护进程退出。")
            try:
                os.remove(stop_file)
            except Exception:
                pass
            break

        try:
            if not is_process_running(target_exe):
                if os.path.exists(target_path):
                    log(f"检测到 {target_exe} 未运行。正在重新启动...")
                    # 启动目标程序，不显示控制台窗口
                    subprocess.Popen([target_path], cwd=base_dir, creationflags=0x08000000)
                else:
                    log(f"错误: 未找到目标文件 {target_path}")
            
            # 每 15 秒检查一次
            time.sleep(15)
        except Exception as e:
            log(f"守护进程运行异常: {e}")
            time.sleep(30)

if __name__ == "__main__":
    main()
