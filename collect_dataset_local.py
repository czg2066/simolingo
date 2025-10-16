"""
Generates a dataset for training on a local machine with multiple GPUs.
Each route is parallelized in its own process.
Monitors the data collection and continues crashed processes.
Best run inside a tmux terminal.
"""

from datetime import datetime
import os
import subprocess
import time
import glob
import json
from pathlib import Path
import random
import re
import shutil, gc, ctypes

# --- 本地化修改：用于管理本地进程的全局字典 ---
# 格式: {process_pid: {"job_file": str, "log_file": str, "result_file": str, "resubmitted": int, "gpu_id": int, "start_time": float}}
max_gpus = 2
active_processes = {}
outtime_pids = []
outtime_pids_t = []
gpu_jobs_num = [0 for i in range(max_gpus)]
# 尝试加载C标准库
libc = ctypes.CDLL("libc.so.6")
# malloc_trim(0) 是一个glibc扩展，用于释放堆顶的空闲内存
# 它只在某些条件下有效
def malloc_trim():
    libc.malloc_trim(0)
def find_free_port(start_range, end_range):
    """
    使用Python的方式查找可用端口，避免复杂的shell命令。
    """
    import socket
    for port in range(start_range, end_range):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", port))
                return port
            except OSError:
                continue
    raise IOError("No free ports found in the specified range.")

def make_local_run_script(code_dir, route_file_number, agent_name, route_file, checkpoint_endpoint, save_pth, seed, carla_root, town, repetition, gpu_id):
    """
    本地化修改：生成一个直接可执行的本地运行脚本。
    不再需要两层脚本，将所有逻辑合并到一个文件中。
    """
    save_dir = Path(save_pth).parent.parent.parent # e.g., database/simlingo_v2_...
    run_files_dir = save_dir / "run_files"
    
    job_name = f"{route_file_number}_Rep{repetition}"
    job_script_path = run_files_dir / "start_scripts" / f"{job_name}.sh"
    log_out_path = run_files_dir / "logs" / f"{job_name}.out"
    log_err_path = run_files_dir / "logs" / f"{job_name}.err"

    # 创建所需目录
    job_script_path.parent.mkdir(parents=True, exist_ok=True)
    log_out_path.parent.mkdir(parents=True, exist_ok=True)

    # 核心运行命令
    run_command = f"""python {code_dir}/leaderboard/leaderboard/leaderboard_evaluator_local.py \\
    --port=$WORLD_PORT \\
    --traffic-manager-port=$TM_PORT \\
    --traffic-manager-seed=$TM_SEED \\
    --routes=$ROUTES \\
    --repetitions=$REPETITIONS \\
    --track=$CHALLENGE_TRACK_CODENAME \\
    --checkpoint=$CHECKPOINT_ENDPOINT \\
    --agent=$TEAM_AGENT \\
    --agent-config=$TEAM_CONFIG \\
    --debug=0 \\
    --resume=$RESUME \\
    --timeout=600
"""

    # 生成完整的bash脚本
    script_template = f"""#!/bin/bash
# --- Environment Setup ---
export SCENARIO_RUNNER_ROOT={code_dir}/scenario_runner_autopilot
export LEADERBOARD_ROOT={code_dir}/leaderboard_autopilot
export CARLA_ROOT={carla_root}
export CARLA_SERVER={carla_root}/CarlaUE4.sh
export PYTHONPATH=$PYTHONPATH:{carla_root}/PythonAPI/carla
export PYTHONPATH=$PYTHONPATH:leaderboard_autopilot
export PYTHONPATH=$PYTHONPATH:scenario_runner_autopilot

# --- Job-specific Parameters ---
export REPETITIONS=1
export TEAM_AGENT={agent_name}
export CHALLENGE_TRACK_CODENAME=MAP
export ROUTES={route_file}
export TOWN={town}
export REPETITION={repetition}
export TM_SEED={seed}
export CHECKPOINT_ENDPOINT={checkpoint_endpoint}
export TEAM_CONFIG={route_file}
export RESUME=1
export DATAGEN=1
export SAVE_PATH={save_pth}
export CUDA_VISIBLE_DEVICES={gpu_id}

# --- Port Allocation ---
export STREAMING_PORT=$(comm -23 <(seq 10000 10400 | sort) <(ss -Htan | awk '{{print $4}}' | cut -d':' -f2 | sort -u) | shuf | head -n 1)
export WORLD_PORT=$(comm -23 <(seq 20000 20400 | sort) <(ss -Htan | awk '{{print $4}}' | cut -d':' -f2 | sort -u) | shuf | head -n 1)
export TM_PORT=$(comm -23 <(seq 30000 30400 | sort) <(ss -Htan | awk '{{print $4}}' | cut -d':' -f2 | sort -u) | shuf | head -n 1)

echo "GPU: $CUDA_VISIBLE_DEVICES"
echo "World Port: $WORLD_PORT"
echo "TM Port: $TM_PORT"
echo "Streaming Port: $STREAMING_PORT"

# --- Start CARLA Server ---
echo "Starting CARLA server..."
bash $CARLA_SERVER --world-port=$WORLD_PORT -opengl -RenderOffScreen -graphicsadapter=$CUDA_VISIBLE_DEVICES -{route_file} &
CARLA_PID=$!
echo "CARLA server started with PID: $CARLA_PID"

# Give CARLA time to initialize
sleep 30

# --- Start Leaderboard Evaluator ---
echo "Starting leaderboard evaluator..."
{run_command}

# --- Cleanup ---
echo "Evaluation finished. Killing CARLA server PID: $CARLA_PID"
pkill -9 -f "CarlaUE4-Linux-Shipping.*-world-port=$WORLD_PORT"
echo "Script finished."
"""

    with open(job_script_path, "w", encoding="utf-8") as f:
        f.write(script_template)
    
    # 赋予执行权限
    os.chmod(job_script_path, 0o755)

    return str(job_script_path), str(log_out_path)


def check_process_log_for_errors(log_file):
    """
    本地化修改：检查指定的日志文件最后几行是否有错误。
    """
    if not os.path.exists(log_file):
        return False

    try:
        with open(log_file, "r", encoding="utf-8") as f:
            # 读取最后10行进行检查
            lines = f.readlines()[-10:]
    except Exception:
        return False

    for line in lines:
        if "Actor" in line and "not found!" in line: return True
        if "Watchdog exception - Timeout" in line: return True
        if "Engine crash handling finished; re-raising signal 11" in line: return True
        if "RuntimeError: " in line: return True # 通用Python运行时错误
    return False

def check_and_manage_processes(max_resubmits=1):
    """
    本地化修改：检查所有活动进程的状态。
    - 移除已完成的进程。
    - 识别并终止卡死或出错的进程。
    - 返回需要重试的任务列表。
    """
    global active_processes, gpu_jobs_num, outtime_pids, outtime_pids_t
    
    finished_pids = []
    tasks_to_resubmit = []

    if not active_processes:
        return tasks_to_resubmit

    for pid, info in list(active_processes.items()):
        # 1. 检查进程是否还在运行
        # poll() 不会阻塞，如果进程结束则返回退出码，否则返回None
        process_handle = subprocess.Popen(f"ps -p {pid}", shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        stdout, _ = process_handle.communicate()
        if str(pid) not in stdout.decode(): # 进程已不存在
            os.system(f"pkill -9 -P {pid}")
            os.system(f"kill -9 {pid}")
            os.system(f'pkill -9 -f "python.*leaderboard_evaluator_local.py.*--routes={info["route"]}"')
            os.system(f'pkill -9 -f "CarlaUE4-Linux-Shipping.*-{info["route"]}"')
            is_finished = False
            # 2. 检查结果文件是否有效
            if os.path.exists(info["result_file"]):
                try:
                    with open(info["result_file"], "r") as f:
                        data = json.load(f)
                    # 这里可以加入更详细的成功判断逻辑，与原脚本类似
                    if data["_checkpoint"]["progress"][0] >= data["_checkpoint"]["progress"][1]:
                        is_finished = True
                except Exception:
                    is_finished = False # JSON文件损坏或不完整
            
            if is_finished:
                print(f"Process {pid} for job {Path(info['job_file']).stem} completed successfully.")
                finished_pids.append(pid)
            elif info["resubmitted"] < max_resubmits:
                print(f"Process {pid} for job {Path(info['job_file']).stem} finished unexpectedly. Adding to resubmit queue.")
                tasks_to_resubmit.append(info)
                finished_pids.append(pid)
            else:
                print(f"Process {pid} for job {Path(info['job_file']).stem} failed and reached max retries.")
                finished_pids.append(pid)
        else:
            # 3. 进程仍在运行，检查是否出错或超时
            has_error = check_process_log_for_errors(info["log_file"])
            if pid in outtime_pids:
                is_timeout = (time.time() - outtime_pids_t[outtime_pids.index(pid)]) > 1 * 1800 # 后面改为半小时超时
            else:
                is_timeout = (time.time() - info["start_time"]) > 2 * 1800 # 假设一小时超时
            
            if has_error:
                reason = "error in log" if has_error else "timeout"
                print(f"Killing process {pid} for job {Path(info['job_file']).stem} due to {reason}.")
                # 强制杀死进程及其子进程
                os.system(f"pkill -9 -P {pid}")
                os.system(f"kill -9 {pid}")
                os.system(f'pkill -9 -f "python.*leaderboard_evaluator_local.py.*--routes={info["route"]}"')
                os.system(f'pkill -9 -f "CarlaUE4-Linux-Shipping.*-{info["route"]}"')
                time.sleep(2) # 等待系统回收资源

                if info["resubmitted"] < max_resubmits:
                    tasks_to_resubmit.append(info)
                else:
                    print(f"Job {Path(info['job_file']).stem} failed and reached max retries.")
                finished_pids.append(pid)
            elif is_timeout:
                outtime_pids_t.append(time.time())
                outtime_pids.append(pid)
                if len(outtime_pids) > 4:
                    outtime_pids.pop(0)
                    outtime_pids_t.pop(0)
                if os.path.exists(info["result_file"]):
                    is_finished = False
                    # 2. 检查结果文件是否有效
                    try:
                        with open(info["result_file"], "r") as f:
                            data = json.load(f)
                        # 这里可以加入更详细的成功判断逻辑，与原脚本类似
                        if data["_checkpoint"]["progress"][0] >= data["_checkpoint"]["progress"][1]:
                            is_finished = True
                    except Exception:
                        is_finished = False # JSON文件损坏或不完整
                    if is_finished:
                        print(f"Process {pid} for job {Path(info['job_file']).stem} completed successfully.")
                        finished_pids.append(pid)
                        os.system(f"pkill -9 -P {pid}")
                        os.system(f"kill -9 {pid}")
                        os.system(f'pkill -9 -f "python.*leaderboard_evaluator_local.py.*--routes={info["route"]}"')
                        os.system(f'pkill -9 -f "CarlaUE4-Linux-Shipping.*-{info["route"]}"')
                        time.sleep(2) # 等待系统回收资源
                    elif info["resubmitted"] < max_resubmits:
                        print(f"Process {pid} for job {Path(info['job_file']).stem} finished unexpectedly. Adding to resubmit queue.")
                        tasks_to_resubmit.append(info)
                        finished_pids.append(pid)
                        os.system(f"pkill -9 -P {pid}")
                        os.system(f"kill -9 {pid}")
                        os.system(f'pkill -9 -f "python.*leaderboard_evaluator_local.py.*--routes={info["route"]}"')
                        os.system(f'pkill -9 -f "CarlaUE4-Linux-Shipping.*-{info["route"]}"')
                        time.sleep(2) # 等待系统回收资源
                    elif time.time() - info["start_time"] > 4 * 1800: #超过4个小时没结束终止这条进程
                        print(f"Process {pid} for job {Path(info['job_file']).stem} failed and reached max retries.")
                        finished_pids.append(pid)
                        os.system(f"pkill -9 -P {pid}")
                        os.system(f"kill -9 {pid}")
                        os.system(f'pkill -9 -f "python.*leaderboard_evaluator_local.py.*--routes={info["route"]}"')
                        os.system(f'pkill -9 -f "CarlaUE4-Linux-Shipping.*-{info["route"]}"')
                        time.sleep(2) # 等待系统回收资源
                    

    # 清理已结束的进程记录
    for pid in finished_pids:
        if pid in active_processes:
            gpu_jobs_num[active_processes[pid]["gpu_id"]] -= 1
            del active_processes[pid]
            
    return tasks_to_resubmit


if __name__ == "__main__":
    
    # --- 配置参数 (请根据您的环境修改) ---
    repetitions = 1
    repetition_start = 0
    id = "six_camera_no_seg_dep"
    # 本地化修改：设置并行任务数，通常等于GPU数量
    max_parallel_jobs = max_gpus # 假设您有双3090
    jobs_per_gpu = 2 # 每个GPU运行多少个任务
    avoid_jobs_gpu = [2]+[1 for i in range(max_gpus-1)] #让第一个GPU少一个任务减小图像渲染负担
    
    for i in range(max_parallel_jobs*jobs_per_gpu):
        os.system(f'pkill -9 -f "python.*leaderboard_evaluator_local.py.*"')

    username = os.getlogin() # 自动获取当前用户名
    code_root = r"/media/czg/R8t/simlingo" # 您的代码根目录
    carla_root = "/home/czg/CARLA_0.9.15" # 您的CARLA根目录
    
    # date = datetime.today().strftime("%Y_%m_%d")
    dataset_name = "simlingo_v2_" + id
    root_folder = r"database/"
    data_save_directory = os.path.join(code_root, root_folder, dataset_name)
    
    route_folder = f"{code_root}/data/simlingo"
    routes = glob.glob(f"{route_folder}/**/*balanced*/*.xml", recursive=True)
    routes_lb1 = glob.glob(f"{route_folder}/**/*lb1*/**/*.xml", recursive=True)
    routes = routes + routes_lb1

    # 将所有待处理的任务放入一个队列
    task_queue = []
    seed_counter = 1000000 * repetition_start - 1
    
    random.seed(42)
    random.shuffle(routes)

    for repetition in range(repetition_start, repetitions):
        for route in routes:
            seed_counter += 1
            try:
                town = re.search('Town(\\d+)', route).group(0)
            except:
                town = 'Town12' # 简化处理

            scenario_type = "/".join(route.split("/")[-5:-1])
            routefile_number = Path(route).stem
            result_file = f"{data_save_directory}/results/{scenario_type}/{routefile_number}_result.json"
            save_path = f"{data_save_directory}/data/{scenario_type}"
            agent_path = f"{code_root}/team_code/data_agent_own.py"
            
            task_info = {
                "code_root": code_root,
                "route_file_number": routefile_number,
                "agent_path": agent_path,
                "route": route,
                "result_file": result_file,
                "save_path": save_path,
                "seed": seed_counter,
                "carla_root": carla_root,
                "town": town,
                "repetition": repetition,
                "resubmitted": 0 # 初始重试次数
            }
            task_queue.append(task_info)

    # --- 主循环：管理任务执行 ---
    job_number = 0
    total_jobs = len(task_queue)
    
    while task_queue or active_processes:
        # 1. 检查并清理已完成/失败的进程
        tasks_to_resubmit = check_and_manage_processes()
        # for task in tasks_to_resubmit:
        #     task["resubmitted"] += 1
        #     task_queue.insert(0, task) # 将需要重试的任务放回队列头部

        # 2. 如果有空闲的槽位，启动新任务
        # while len(active_processes) < max_parallel_jobs*jobs_per_gpu and task_queue:
        while sum([x + y for x, y in zip(gpu_jobs_num, avoid_jobs_gpu)]) < max_parallel_jobs*jobs_per_gpu and task_queue:
            job_number += 1
            task = task_queue.pop(0)

            # 读取运行结果，判断是否继续运行任务
            if os.path.exists(task["result_file"]):
                # 检查结果文件是否有效
                try:
                    with open(task["result_file"], "r") as f:
                        data = json.load(f)
                    # 这里可以加入更详细的成功判断逻辑，与原脚本类似
                    if data["_checkpoint"]["progress"][0] >= data["_checkpoint"]["progress"][1]:
                        print(f"Job {task['route_file_number']} completed successfully.")
                        continue
                except Exception:
                    pass
            # 分配GPU ID (轮询方式)
            # gpu_id = len(active_processes) % max_parallel_jobs
            # for i in range(len(gpu_jobs_num)):
            #     if gpu_jobs_num[i] < jobs_per_gpu:
            #         gpu_id = i
            #         gpu_jobs_num[gpu_id] += 1
            #         break
            now_gpu_jobs = [x + y for x, y in zip(gpu_jobs_num, avoid_jobs_gpu)]
            gpu_id = now_gpu_jobs.index(min(now_gpu_jobs))
            gpu_jobs_num[gpu_id] += 1
            
            print(f"[{job_number}/{total_jobs}] Starting job {task['route_file_number']} on GPU {gpu_id}! Now GPU Jobs Num: {gpu_jobs_num}")

            # 创建运行脚本
            script_path, log_path = make_local_run_script(
                task["code_root"], task["route_file_number"], task["agent_path"], task["route"],
                task["result_file"], task["save_path"], task["seed"], task["carla_root"],
                task["town"], task["repetition"], gpu_id
            )
            
            # 使用Popen启动脚本，并重定向输出
            log_file_handle = open(log_path, 'w')
            process = subprocess.Popen(
                ["bash", script_path],
                stdout=log_file_handle,
                stderr=subprocess.STDOUT
            )
            
            # 记录活动进程信息
            active_processes[process.pid] = {
                "code_root": task["code_root"],
                "route_file_number": task["route_file_number"],
                "agent_path": task["agent_path"],
                "route": task["route"],
                "job_file": script_path,
                "log_file": log_path,
                "result_file": task["result_file"],
                "resubmitted": task["resubmitted"],
                "save_path": task["save_path"],
                "seed": task["seed"],
                "carla_root": task["carla_root"],
                "town": task["town"],
                "repetition": task["repetition"],
                "resubmitted": task["resubmitted"],
                "gpu_id": gpu_id,
                "start_time": time.time()
            }
            time.sleep(10) # 错开启动时间，避免资源竞争

        # 3. 等待一段时间再进行下一轮检查
        active_processes_print = [f'''Route:{v["route_file_number"]} PID:{k} GPU:{v["gpu_id"]} start time:{time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(v["start_time"]))}''' for k, v in active_processes.items()]
        jobs_print = ''
        for job in active_processes_print:
            jobs_print += job + '\n'
        print(f"--------- Status {time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(time.time()))} --------- \n{jobs_print}jobs running, {job_number} jobs fihished. {len(task_queue)} jobs in queue. Waiting for 60 seconds...")
        # 尝试释放内存
        malloc_trim()
        gc.collect()
        time.sleep(60)

    print("All data collection tasks have been completed.")

